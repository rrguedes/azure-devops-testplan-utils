"""Read current test point outcomes, rather than historical test runs."""

import base64
import json
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime
from email.message import Message
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener


Progress = Callable[[str, int | None, int | None], None]


class ReportError(Exception):
    """A configuration, API, or response validation error."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(
        self,
        req: Request,
        fp: object,
        code: int,
        msg: str,
        headers: Message,
        newurl: str,
    ) -> None:
        return None


def _object(value: object, field: str) -> dict[str, object]:
    if not isinstance(value, dict) or not all(isinstance(k, str) for k in value):
        raise ReportError(f"Resposta invalida: {field} deve ser um objeto.")
    return value


def _id(value: object, field: str) -> int:
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        value = int(value)
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ReportError(f"Resposta invalida: {field} deve ser um ID positivo.")
    return value


def _text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ReportError(f"Resposta invalida: {field} deve ser um texto nao vazio.")
    return value


@dataclass(frozen=True)
class PlanReport:
    plan_id: int
    plan_name: str
    total: int
    executed: int
    not_executed: int
    passed: int
    failed: int
    not_applicable: int
    other: int
    completion_percent: float
    other_outcomes: dict[str, int]


class AzureDevOpsClient:
    def __init__(self, organization: str, project: str, pat: str) -> None:
        organization = organization.strip()
        project = project.strip()
        if not organization or any(c in organization for c in "/\\?#:"):
            raise ReportError("Informe somente o nome da organizacao, nao uma URL.")
        if not project or not pat.strip():
            raise ReportError("Projeto e AZURE_DEVOPS_PAT sao obrigatorios.")
        self._api_url = (
            f"https://dev.azure.com/{quote(organization, safe='')}/"
            f"{quote(project, safe='')}/_apis"
        )
        self.base_url = f"{self._api_url}/testplan"
        credentials = base64.b64encode(f":{pat}".encode("utf-8")).decode("ascii")
        self._authorization = f"Basic {credentials}"
        self._opener = build_opener(_NoRedirect())

    def _pages(
        self, path: str, parameters: dict[str, str], *, area: str = "testplan",
        on_page: Callable[[int], None] | None = None,
    ) -> Iterator[dict[str, object]]:
        query = {"api-version": "7.1", **parameters}
        seen_tokens: set[str] = set()
        page = 0
        while True:
            page += 1
            if on_page:
                on_page(page)
            request = Request(
                f"{self._api_url}/{area}/{path}?{urlencode(query)}",
                headers={
                    "Accept": "application/json",
                    "Authorization": self._authorization,
                },
            )
            try:
                with self._opener.open(request, timeout=30) as response:
                    payload = _object(json.load(response), "resposta")
                    token = response.headers.get("x-ms-continuationtoken")
            except HTTPError as exc:
                status = exc.code
                exc.close()
                hint = {
                    401: "Verifique o PAT e sua validade.",
                    403: (
                        "Verifique o escopo Test Management (Read), "
                        "Work Items (Read) ao selecionar planos recentes, e as permissoes."
                    ),
                    404: "Verifique a organizacao e o projeto.",
                    429: "Limite da API atingido; tente novamente mais tarde.",
                }.get(status, "Verifique o servico e a autenticacao (sem redirecionamentos).")
                raise ReportError(f"Azure DevOps retornou HTTP {status}. {hint}") from exc
            except (URLError, TimeoutError, OSError) as exc:
                raise ReportError(
                    "Falha de conexao com Azure DevOps; verifique rede, proxy e certificado."
                ) from exc
            except (ValueError, UnicodeError) as exc:
                raise ReportError(
                    "Azure DevOps nao retornou JSON valido; verifique a autenticacao."
                ) from exc

            values = payload.get("value")
            if not isinstance(values, list):
                raise ReportError("Resposta invalida: a lista 'value' esta ausente.")
            for value in values:
                yield _object(value, "item de value")
            if not token:
                return
            if token in seen_tokens:
                raise ReportError("A API repetiu o token de paginacao.")
            seen_tokens.add(token)
            query["continuationToken"] = token

    def _latest_plans(
        self, plans: list[dict[str, object]], limit: int,
        progress: Progress | None = None,
    ) -> list[dict[str, object]]:
        by_id = {_id(plan.get("id"), "plan.id"): plan for plan in plans}
        ids = list(by_id)
        created_dates: dict[int, datetime] = {}
        for offset in range(0, len(ids), 200):
            batch = ids[offset:offset + 200]
            if progress:
                progress("Consultando datas dos planos", offset, len(ids))
            items = self._pages(
                "workitems",
                {
                    "ids": ",".join(str(plan_id) for plan_id in batch),
                    "fields": "System.CreatedDate",
                    "errorPolicy": "Fail",
                },
                area="wit",
            )
            for item in items:
                item_id = _id(item.get("id"), "workitem.id")
                if item_id not in batch or item_id in created_dates:
                    raise ReportError("Resposta invalida: work item inesperado ou duplicado.")
                fields = _object(item.get("fields"), "workitem.fields")
                value = _text(fields.get("System.CreatedDate"), "System.CreatedDate")
                try:
                    created = datetime.fromisoformat(value)
                except ValueError as exc:
                    raise ReportError("Resposta invalida: System.CreatedDate invalida.") from exc
                if created.tzinfo is None:
                    raise ReportError("Resposta invalida: System.CreatedDate sem fuso horario.")
                created_dates[item_id] = created
            if any(plan_id not in created_dates for plan_id in batch):
                raise ReportError("A API nao retornou a data de criacao de todos os planos.")
            if progress:
                progress("Consultando datas dos planos", offset + len(batch), len(ids))
        ordered_ids = sorted(ids, key=lambda plan_id: (created_dates[plan_id], plan_id), reverse=True)
        return [by_id[plan_id] for plan_id in ordered_ids[:limit]]

    def reports(
        self, limit: int | None = None, *, contains: str | None = None,
        progress: Progress | None = None,
    ) -> list[PlanReport]:
        if limit is not None and (
            isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0
        ):
            raise ReportError("O limite de planos deve ser um inteiro positivo.")
        if contains is not None and (not isinstance(contains, str) or not contains.strip()):
            raise ReportError("O filtro de titulo deve ser um texto nao vazio.")
        reports: list[PlanReport] = []
        plans: Iterator[dict[str, object]] = (
            plan
            for plan in self._pages(
                "plans", {"filterActivePlans": "true", "includePlanDetails": "true"},
                on_page=(
                    lambda page: progress(f"Consultando planos (pagina {page})", None, None)
                ) if progress else None,
            )
            if _text(plan.get("state"), "plan.state").casefold() == "active"
            and (
                contains is None
                or contains.casefold() in _text(plan.get("name"), "plan.name").casefold()
            )
        )
        total_plans: int | None = None
        if limit is not None:
            selected = self._latest_plans(list(plans), limit, progress)
            total_plans = len(selected)
            plans = iter(selected)
            if progress and not selected:
                progress("Nenhum plano correspondente encontrado", 0, 0)
        for plan in plans:
            plan_id = _id(plan.get("id"), "plan.id")
            name = _text(plan.get("name"), "plan.name")
            root = _object(plan.get("rootSuite"), "plan.rootSuite")
            root_id = _id(root.get("id"), "plan.rootSuite.id")
            points = self._pages(
                f"Plans/{plan_id}/Suites/{root_id}/TestPoint",
                {"isRecursive": "true", "includePointDetails": "true"},
                on_page=(
                    lambda page: progress(
                        f"Plano {plan_id}: pontos (pagina {page})", len(reports), total_plans
                    )
                ) if progress else None,
            )
            counts: Counter[str] = Counter()
            seen_points: set[int] = set()
            for point in points:
                point_id = _id(point.get("id"), "point.id")
                if point_id in seen_points:
                    continue
                seen_points.add(point_id)
                results = _object(point.get("results"), "point.results")
                outcome = _text(results.get("outcome"), "point.results.outcome")
                counts[outcome.casefold()] += 1

            passed = counts.pop("passed", 0)
            failed = counts.pop("failed", 0)
            not_applicable = counts.pop("notapplicable", 0)
            not_executed = counts.pop("none", 0) + counts.pop("notexecuted", 0)
            executed = passed + failed + not_applicable
            total = len(seen_points)
            reports.append(
                PlanReport(
                    plan_id=plan_id,
                    plan_name=name,
                    total=total,
                    executed=executed,
                    not_executed=not_executed,
                    passed=passed,
                    failed=failed,
                    not_applicable=not_applicable,
                    other=sum(counts.values()),
                    completion_percent=round(100 * executed / total, 2) if total else 0.0,
                    other_outcomes=dict(sorted(counts.items())),
                )
            )
            if progress:
                progress(f"Plano {plan_id} concluido", len(reports), total_plans)
        return reports
