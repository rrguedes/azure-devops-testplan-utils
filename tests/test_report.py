import csv
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

from azure_devops_testplan_utils.cli import ProgressDisplay, main, write_report
from azure_devops_testplan_utils.report import AzureDevOpsClient, ReportError


def response(payload: object, token: str | None = None) -> MagicMock:
    result = MagicMock()
    result.__enter__.return_value = result
    result.read.return_value = json.dumps(payload).encode("utf-8")
    result.headers.get.return_value = token
    return result


def plan(plan_id: int = 1, state: str = "Active") -> dict[str, object]:
    return {
        "id": plan_id, "name": f"Plano {plan_id}", "state": state,
        "rootSuite": {"id": plan_id + 100},
    }


def point(point_id: int, outcome: str) -> dict[str, object]:
    return {
        "id": point_id, "results": {"outcome": outcome},
        "testCaseReference": {"id": 123},
    }


class ReportTests(unittest.TestCase):
    def setUp(self) -> None:
        dotenv_patch = patch("azure_devops_testplan_utils.cli.load_dotenv", return_value=False)
        dotenv_patch.start()
        self.addCleanup(dotenv_patch.stop)
        opener_patch = patch("azure_devops_testplan_utils.report.build_opener")
        self.opener = opener_patch.start().return_value
        self.addCleanup(opener_patch.stop)
        self.client = AzureDevOpsClient("org", "Meu Projeto", "test-token")

    def test_pagination_recursive_points_and_exact_metrics(self) -> None:
        self.opener.open.side_effect = [
            response({"value": [plan(), plan(2, "Inactive")]}, "plans +/="),
            response({"value": [
                point(1, "Passed"), point(2, "failed"), point(3, "notApplicable"),
                point(4, "none"), point(5, "notExecuted"),
            ]}, "points +/="),
            response({"value": [
                point(1, "Passed"), point(6, "blocked"), point(7, "paused"),
                point(8, "inProgress"), point(9, "aborted"), point(10, "futureOutcome"),
            ]}),
            response({"value": [plan(3)]}),
            response({"value": []}),
        ]
        reports = self.client.reports()
        self.assertEqual(len(reports), 2)
        report, empty = reports
        self.assertEqual(
            (report.total, report.executed, report.not_executed, report.passed,
             report.failed, report.not_applicable, report.other, report.completion_percent),
            (10, 3, 2, 1, 1, 1, 5, 30.0),
        )
        self.assertEqual(report.other_outcomes, {
            "aborted": 1, "blocked": 1, "futureoutcome": 1, "inprogress": 1, "paused": 1,
        })
        self.assertEqual((empty.total, empty.completion_percent), (0, 0.0))
        requests = [call.args[0] for call in self.opener.open.call_args_list]
        queries = [parse_qs(urlsplit(request.full_url).query) for request in requests]
        self.assertIn("/org/Meu%20Projeto/_apis/testplan/", requests[0].full_url)
        self.assertEqual(queries[0]["filterActivePlans"], ["true"])
        self.assertEqual(queries[0]["includePlanDetails"], ["true"])
        self.assertIn("/Plans/1/Suites/101/TestPoint", requests[1].full_url)
        self.assertEqual(queries[1]["isRecursive"], ["true"])
        self.assertEqual(queries[2]["continuationToken"], ["points +/="])
        self.assertEqual(queries[3]["continuationToken"], ["plans +/="])
        for request, query in zip(requests, queries):
            self.assertEqual(query["api-version"], ["7.1"])
            self.assertTrue(request.get_header("Authorization").startswith("Basic "))

    def test_unknown_and_unspecified_outcomes_are_not_treated_as_unexecuted(self) -> None:
        self.opener.open.side_effect = [
            response({"value": [plan()]}),
            response({"value": [point(1, "unspecified"), point(2, "newStatus")]}),
        ]
        report = self.client.reports()[0]
        self.assertEqual((report.executed, report.not_executed, report.other), (0, 0, 2))
        self.assertEqual(report.completion_percent, 0.0)

    def test_limit_selects_exactly_five_newest_active_plans_across_pages(self) -> None:
        dates = {
            10: "2026-01-07T00:00:00Z", 70: "2026-01-01T00:00:00Z",
            20: "2026-01-06T00:00:00Z", 60: "2026-01-03T00:00:00Z",
            30: "2026-01-05T00:00:00Z", 50: "2026-01-04T00:00:00Z",
            40: "2026-01-02T00:00:00Z",
        }
        self.opener.open.side_effect = [
            response({"value": [plan(80, "Inactive"), plan(70), plan(60), plan(10)]}, "next"),
            response({"value": [plan(40), plan(20), plan(50), plan(30)]}),
            response({"value": [
                {"id": plan_id, "fields": {"System.CreatedDate": date}}
                for plan_id, date in dates.items()
            ]}),
            *[response({"value": [point(1, "passed")]}) for _ in range(5)],
        ]
        reports = self.client.reports(limit=5)
        self.assertEqual([report.plan_id for report in reports], [10, 20, 30, 50, 60])
        self.assertTrue(all(report.completion_percent == 100.0 for report in reports))
        requests = [call.args[0] for call in self.opener.open.call_args_list]
        self.assertEqual(len(requests), 8)
        self.assertIn("/wit/workitems?", requests[2].full_url)
        query = parse_qs(urlsplit(requests[2].full_url).query)
        self.assertEqual(set(query["ids"][0].split(",")), {str(key) for key in dates})
        self.assertEqual(query["fields"], ["System.CreatedDate"])
        self.assertEqual(query["errorPolicy"], ["Fail"])
        for request, plan_id in zip(requests[3:], [10, 20, 30, 50, 60]):
            self.assertIn(f"/Plans/{plan_id}/", request.full_url)

    def test_limit_above_available_count_orders_timezones_and_breaks_ties(self) -> None:
        self.opener.open.side_effect = [
            response({"value": [plan(1), plan(2), plan(3)]}),
            response({"value": [
                {"id": 1, "fields": {"System.CreatedDate": "2026-01-02T00:00:00+02:00"}},
                {"id": 2, "fields": {"System.CreatedDate": "2026-01-01T23:00:00Z"}},
                {"id": 3, "fields": {"System.CreatedDate": "2026-01-01T22:00:00Z"}},
            ]}),
            *[response({"value": []}) for _ in range(3)],
        ]
        self.assertEqual(
            [report.plan_id for report in self.client.reports(limit=10)], [2, 3, 1]
        )

    def test_limit_batches_creation_date_requests_at_200_items(self) -> None:
        self.opener.open.side_effect = [
            response({"value": [plan(plan_id) for plan_id in range(1, 202)]}),
            response({"value": [
                {"id": plan_id, "fields": {"System.CreatedDate": "2026-01-01T00:00:00Z"}}
                for plan_id in range(1, 201)
            ]}),
            response({"value": [
                {"id": 201, "fields": {"System.CreatedDate": "2026-01-02T00:00:00Z"}},
            ]}),
            response({"value": []}),
        ]
        self.assertEqual([report.plan_id for report in self.client.reports(limit=1)], [201])
        calls = self.opener.open.call_args_list
        query = parse_qs(urlsplit(calls[1].args[0].full_url).query)
        self.assertEqual(len(query["ids"][0].split(",")), 200)
        query = parse_qs(urlsplit(calls[2].args[0].full_url).query)
        self.assertEqual(query["ids"], ["201"])

    def test_limit_without_active_plans_skips_work_items(self) -> None:
        self.opener.open.return_value = response({"value": [plan(state="Inactive")]})
        self.assertEqual(self.client.reports(limit=5), [])
        self.assertEqual(self.opener.open.call_count, 1)

    def test_contains_filters_before_selecting_five_most_recent(self) -> None:
        plans = [
            {**plan(plan_id), "name": f"{'GEOFENCE' if plan_id % 2 else 'Teste geofence'} {plan_id}"}
            for plan_id in range(1, 7)
        ]
        plans.extend([{**plan(7), "name": "Outro"}, {**plan(8, "Inactive"), "name": "Geofence"}])
        self.opener.open.side_effect = [
            response({"value": plans[:4]}, "next"),
            response({"value": plans[4:]}),
            response({"value": [
                {"id": plan_id, "fields": {
                    "System.CreatedDate": f"2026-01-0{plan_id}T00:00:00Z",
                }}
                for plan_id in range(1, 7)
            ]}),
            *[response({"value": []}) for _ in range(5)],
        ]
        reports = self.client.reports(limit=5, contains="Geofence")
        self.assertEqual([report.plan_id for report in reports], [6, 5, 4, 3, 2])
        request = self.opener.open.call_args_list[2].args[0]
        self.assertEqual(set(parse_qs(urlsplit(request.full_url).query)["ids"][0].split(",")),
                         {str(plan_id) for plan_id in range(1, 7)})
        self.assertEqual(self.opener.open.call_count, 8)

    def test_contains_with_all_and_without_matches(self) -> None:
        self.opener.open.side_effect = [
            response({"value": [
                {**plan(1), "name": "Geofence inicio"},
                {**plan(2), "name": "Outro"},
                {**plan(3), "name": "Teste GEOFENCE"},
            ]}),
            response({"value": []}),
            response({"value": []}),
        ]
        self.assertEqual(
            [report.plan_id for report in self.client.reports(contains="geofence")], [1, 3]
        )
        self.assertEqual(self.opener.open.call_count, 3)
        self.opener.open.reset_mock()
        self.opener.open.side_effect = [response({"value": [plan()]})]
        self.assertEqual(self.client.reports(limit=3, contains="ausente"), [])
        self.assertEqual(self.opener.open.call_count, 1)

    def test_cli_no_matches_explains_filter(self) -> None:
        self.opener.open.return_value = response({"value": [plan()]})
        with patch.dict(os.environ, {
            "AZURE_DEVOPS_ORGANIZATION": "org",
            "AZURE_DEVOPS_PROJECT": "project",
            "AZURE_DEVOPS_PAT": "test-token",
        }, clear=True), patch("sys.argv", ["report", "--contains", "ausente"]), \
                patch("sys.stdout", new_callable=io.StringIO) as stdout:
            main()
        self.assertIn("corresponde ao filtro", stdout.getvalue())

    def test_contains_rejects_empty_filter(self) -> None:
        for value in ("", "  "):
            with self.subTest(value=value), self.assertRaises(ReportError):
                self.client.reports(contains=value)
            with patch("sys.argv", ["report", "--contains", value]), \
                    patch("sys.stderr", new_callable=io.StringIO) as stderr:
                with self.assertRaises(SystemExit) as caught:
                    main()
            self.assertEqual(caught.exception.code, 2)
            self.assertIn("--contains", stderr.getvalue())
        self.opener.open.assert_not_called()

    def test_limit_fails_when_creation_dates_cannot_be_trusted(self) -> None:
        for items in (
            [],
            [{"id": 1, "fields": {}}],
            [{"id": 1, "fields": {"System.CreatedDate": "invalid"}}],
            [{"id": 1, "fields": {"System.CreatedDate": "2026-01-01T00:00:00"}}],
            [{"id": 2, "fields": {"System.CreatedDate": "2026-01-01T00:00:00Z"}}],
        ):
            with self.subTest(items=items):
                self.opener.open.reset_mock()
                self.opener.open.side_effect = [
                    response({"value": [plan()]}), response({"value": items}),
                ]
                with self.assertRaises(ReportError):
                    self.client.reports(limit=5)
                self.assertEqual(self.opener.open.call_count, 2)

    def test_rounding_and_output_formats(self) -> None:
        self.opener.open.side_effect = [
            response({"value": [{**plan(), "name": 'Plano "A", regressao'}]}),
            response({"value": [point(1, "passed"), point(2, "none"), point(3, "blocked")]}),
        ]
        reports = self.client.reports()
        self.assertEqual(reports[0].completion_percent, 33.33)
        stream = io.StringIO()
        write_report(reports, "json", stream)
        self.assertEqual(json.loads(stream.getvalue())[0]["other_outcomes"], {"blocked": 1})
        stream = io.StringIO()
        write_report(reports, "csv", stream)
        rows = list(csv.DictReader(io.StringIO(stream.getvalue())))
        self.assertEqual(rows[0]["plan_name"], 'Plano "A", regressao')
        self.assertEqual(json.loads(rows[0]["other_outcomes"]), {"blocked": 1})
        stream = io.StringIO()
        write_report(reports, "table", stream)
        self.assertIn("33.33%", stream.getvalue())
        self.assertIn("Nao executados", stream.getvalue())

    def test_no_active_plans_and_empty_exports(self) -> None:
        self.opener.open.return_value = response({"value": [plan(state="Inactive")]})
        self.assertEqual(self.client.reports(), [])
        self.assertEqual(self.opener.open.call_count, 1)
        for output_format in ("table", "json", "csv"):
            with self.subTest(output_format=output_format):
                stream = io.StringIO()
                write_report([], output_format, stream)
                if output_format == "json":
                    self.assertEqual(json.loads(stream.getvalue()), [])
                elif output_format == "csv":
                    reader = csv.DictReader(io.StringIO(stream.getvalue()))
                    self.assertIn("completion_percent", reader.fieldnames or [])
                    self.assertEqual(list(reader), [])
                else:
                    self.assertIn("Nenhum plano", stream.getvalue())

    def test_malformed_responses_fail_instead_of_reporting_zero(self) -> None:
        cases = [
            [response({})],
            [response({"value": [plan()]}), response({"value": [{"id": 1}]})],
            [response({"value": [plan()]}),
             response({"value": [{"id": 1, "results": {"outcome": None}}]})],
            [response({"value": [{**plan(), "rootSuite": None}]})],
        ]
        for replies in cases:
            with self.subTest(replies=len(replies)):
                self.opener.open.side_effect = replies
                with self.assertRaises(ReportError):
                    self.client.reports()

    def test_repeated_continuation_token_fails(self) -> None:
        self.opener.open.side_effect = [
            response({"value": []}, "same"),
            response({"value": []}, "same"),
        ]
        with self.assertRaisesRegex(ReportError, "repetiu"):
            self.client.reports()

    def test_http_and_connection_errors_are_explicit(self) -> None:
        for code in (302, 401, 403, 404, 429, 500):
            with self.subTest(code=code):
                self.opener.open.side_effect = HTTPError(
                    "https://dev.azure.com/org", code, "test", {}, io.BytesIO(b"secret")
                )
                with self.assertRaisesRegex(ReportError, f"HTTP {code}") as caught:
                    self.client.reports()
                self.assertNotIn("secret", str(caught.exception))
        self.opener.open.side_effect = URLError("unavailable")
        with self.assertRaisesRegex(ReportError, "conexao"):
            self.client.reports()

    def test_non_json_authentication_response_fails(self) -> None:
        reply = response({})
        reply.read.return_value = b"<html>Sign in</html>"
        self.opener.open.return_value = reply
        with self.assertRaisesRegex(ReportError, "JSON valido"):
            self.client.reports()

    def test_cli_writes_utf8_csv(self) -> None:
        self.opener.open.side_effect = [
            response({"value": [plan()]}),
            response({"value": [
                {"id": 1, "fields": {"System.CreatedDate": "2026-01-01T00:00:00Z"}},
            ]}),
            response({"value": [point(1, "notApplicable")]}),
        ]
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "report.csv"
            with patch.dict(os.environ, {
                "AZURE_DEVOPS_ORGANIZATION": "org",
                "AZURE_DEVOPS_PROJECT": "project",
                "AZURE_DEVOPS_PAT": "test-token",
            }, clear=True), patch("sys.argv", [
                "report", "--format", "csv", "--output", str(destination),
            ]):
                main()
            with destination.open(encoding="utf-8", newline="") as stream:
                row = next(csv.DictReader(stream))
            self.assertEqual(row["completion_percent"], "100.0")
            self.assertEqual(row["executed"], "1")

    def test_cli_default_selects_three_most_recent(self) -> None:
        self.opener.open.side_effect = [
            response({"value": [plan(1), plan(2), plan(3), plan(4)]}),
            response({"value": [
                {"id": plan_id, "fields": {
                    "System.CreatedDate": f"2026-01-0{plan_id}T00:00:00Z",
                }}
                for plan_id in range(1, 5)
            ]}),
            *[response({"value": []}) for _ in range(3)],
        ]
        with patch.dict(os.environ, {
            "AZURE_DEVOPS_ORGANIZATION": "org",
            "AZURE_DEVOPS_PROJECT": "project",
            "AZURE_DEVOPS_PAT": "test-token",
        }, clear=True), patch("sys.argv", ["report", "--format", "json"]), \
                patch("sys.stdout", new_callable=io.StringIO) as stdout:
            main()
        self.assertEqual([report["plan_id"] for report in json.loads(stdout.getvalue())], [4, 3, 2])
        self.assertEqual(self.opener.open.call_count, 5)

    def test_cli_failure_does_not_create_partial_output(self) -> None:
        self.opener.open.side_effect = [
            response({"value": [plan(), plan(2)]}),
            response({"value": [
                {"id": 1, "fields": {"System.CreatedDate": "2026-01-02T00:00:00Z"}},
                {"id": 2, "fields": {"System.CreatedDate": "2026-01-01T00:00:00Z"}},
            ]}),
            response({"value": []}),
            URLError("unavailable"),
        ]
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "report.json"
            with patch.dict(os.environ, {
                "AZURE_DEVOPS_ORGANIZATION": "org",
                "AZURE_DEVOPS_PROJECT": "project",
                "AZURE_DEVOPS_PAT": "test-token",
            }, clear=True), patch("sys.argv", [
                "report", "--format", "json", "--output", str(destination),
            ]), patch("sys.stderr", new_callable=io.StringIO) as stderr:
                with self.assertRaises(SystemExit) as caught:
                    main()
                self.assertEqual(caught.exception.code, 1)
                self.assertIn("conexao", stderr.getvalue())
            self.assertFalse(destination.exists())

    def test_cli_requires_pat(self) -> None:
        with patch.dict(os.environ, {}, clear=True), patch("sys.argv", [
            "report", "--organization", "org", "--project", "project",
        ]), patch("sys.stderr", new_callable=io.StringIO) as stderr:
            with self.assertRaises(SystemExit) as caught:
                main()
            self.assertEqual(caught.exception.code, 2)
            self.assertIn("AZURE_DEVOPS_PAT", stderr.getvalue())
        self.opener.open.assert_not_called()

    def test_progress_tracks_pages_dates_and_completed_plans(self) -> None:
        self.opener.open.side_effect = [
            response({"value": [plan()]}, "next"),
            response({"value": [plan(2)]}),
            response({"value": [
                {"id": 1, "fields": {"System.CreatedDate": "2026-01-02T00:00:00Z"}},
                {"id": 2, "fields": {"System.CreatedDate": "2026-01-01T00:00:00Z"}},
            ]}),
            response({"value": []}, "next"),
            response({"value": []}),
            response({"value": []}),
        ]
        progress = MagicMock()
        self.client.reports(limit=3, progress=progress)
        self.assertEqual(progress.call_args_list, [
            unittest.mock.call("Consultando planos (pagina 1)", None, None),
            unittest.mock.call("Consultando planos (pagina 2)", None, None),
            unittest.mock.call("Consultando datas dos planos", 0, 2),
            unittest.mock.call("Consultando datas dos planos", 2, 2),
            unittest.mock.call("Plano 1: pontos (pagina 1)", 0, 2),
            unittest.mock.call("Plano 1: pontos (pagina 2)", 0, 2),
            unittest.mock.call("Plano 1 concluido", 1, 2),
            unittest.mock.call("Plano 2: pontos (pagina 1)", 1, 2),
            unittest.mock.call("Plano 2 concluido", 2, 2),
        ])

    def test_progress_display_handles_empty_selection(self) -> None:
        stream = io.StringIO()
        display = ProgressDisplay(stream)
        display.update("Consultando planos", None, None)
        display.update("Nenhum plano ativo encontrado", 0, 0)
        display.finish()
        self.assertIn("[####################] 0/0 Nenhum plano", stream.getvalue())
        self.assertTrue(stream.getvalue().endswith("\n"))

    def test_cli_progress_goes_to_terminal_stderr_not_json(self) -> None:
        self.opener.open.side_effect = [
            response({"value": [plan()]}),
            response({"value": [
                {"id": 1, "fields": {"System.CreatedDate": "2026-01-01T00:00:00Z"}},
            ]}),
            response({"value": []}),
        ]
        stderr = io.StringIO()
        with patch.object(stderr, "isatty", return_value=True), patch("sys.stderr", stderr), \
                patch("sys.stdout", new_callable=io.StringIO) as stdout, \
                patch.dict(os.environ, {
                    "AZURE_DEVOPS_ORGANIZATION": "org",
                    "AZURE_DEVOPS_PROJECT": "project",
                    "AZURE_DEVOPS_PAT": "test-token",
                }, clear=True), patch("sys.argv", ["report", "--format", "json"]):
            main()
        self.assertEqual(json.loads(stdout.getvalue())[0]["plan_id"], 1)
        self.assertIn("[####################] 1/1", stderr.getvalue())
        self.assertTrue(stderr.getvalue().endswith("\n"))

    def test_cli_rejects_nonpositive_or_noninteger_limits(self) -> None:
        for value in ("0", "-1", "five", "1.5"):
            with self.subTest(value=value), patch.dict(os.environ, {}, clear=True), patch(
                "sys.argv", ["report", "--limit", value]
            ), patch("sys.stderr", new_callable=io.StringIO) as stderr:
                with self.assertRaises(SystemExit) as caught:
                    main()
                self.assertEqual(caught.exception.code, 2)
                self.assertIn("--limit", stderr.getvalue())
        self.opener.open.assert_not_called()


class DotenvTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.directory = Path(directory)
        self.enterContext(patch("azure_devops_testplan_utils.cli.Path.cwd", return_value=self.directory))
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.enterContext(patch("sys.argv", ["report", "--format", "json"]))
        self.enterContext(patch("sys.stdout", new_callable=io.StringIO))
        self.client = self.enterContext(patch("azure_devops_testplan_utils.cli.AzureDevOpsClient"))
        self.client.return_value.reports.return_value = []

    def write_env(self) -> None:
        (self.directory / ".env").write_text(
            'AZURE_DEVOPS_ORGANIZATION=file-org\n'
            'AZURE_DEVOPS_PROJECT="Projeto de valida\u00e7\u00e3o"\n'
            'AZURE_DEVOPS_PAT=file-token\n',
            encoding="utf-8",
        )

    def test_loads_configuration_from_utf8_dotenv(self) -> None:
        self.write_env()
        main()
        self.client.assert_called_once_with(
            "file-org", "Projeto de valida\u00e7\u00e3o", "file-token"
        )

    def test_environment_and_arguments_take_precedence(self) -> None:
        self.write_env()
        os.environ.update({
            "AZURE_DEVOPS_ORGANIZATION": "environment-org",
            "AZURE_DEVOPS_PROJECT": "environment-project",
            "AZURE_DEVOPS_PAT": "environment-token",
        })
        main()
        self.client.assert_called_with(
            "environment-org", "environment-project", "environment-token"
        )
        with patch("sys.argv", [
            "report", "--organization", "argument-org",
            "--project", "argument-project", "--format", "json",
        ]):
            main()
        self.client.assert_called_with(
            "argument-org", "argument-project", "environment-token"
        )

    def test_configuration_without_dotenv_still_works(self) -> None:
        os.environ.update({
            "AZURE_DEVOPS_ORGANIZATION": "environment-org",
            "AZURE_DEVOPS_PROJECT": "environment-project",
            "AZURE_DEVOPS_PAT": "environment-token",
        })
        main()
        self.client.assert_called_once_with(
            "environment-org", "environment-project", "environment-token"
        )

    def test_cli_forwards_limit(self) -> None:
        self.write_env()
        with patch("sys.argv", ["report", "--limit", "5", "--format", "json"]):
            main()
        self.client.return_value.reports.assert_called_once_with(
            limit=5, contains=None, progress=None
        )

    def test_cli_defaults_to_three_and_all_removes_limit(self) -> None:
        self.write_env()
        for arguments, limit in (([], 3), (["--limit"], 3), (["--all"], None)):
            with self.subTest(arguments=arguments), patch("sys.argv", ["report", *arguments]):
                self.client.return_value.reports.reset_mock()
                main()
                self.client.return_value.reports.assert_called_once_with(
                    limit=limit, contains=None, progress=None
                )

    def test_cli_forwards_contains_with_limit(self) -> None:
        self.write_env()
        with patch("sys.argv", [
            "report", "--contains", "Geofence", "--limit", "5", "--format", "json",
        ]):
            main()
        self.client.return_value.reports.assert_called_once_with(
            limit=5, contains="Geofence", progress=None
        )


if __name__ == "__main__":
    unittest.main()
