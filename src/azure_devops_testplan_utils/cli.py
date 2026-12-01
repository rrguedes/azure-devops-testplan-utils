import argparse
import csv
import json
import os
import sys
from dataclasses import asdict, fields
from pathlib import Path
from typing import TextIO

from dotenv import load_dotenv

from .report import AzureDevOpsClient, PlanReport, ReportError


class ProgressDisplay:
    def __init__(self, stream: TextIO) -> None:
        self.stream = stream
        self.width = 0

    def update(self, message: str, current: int | None, total: int | None) -> None:
        if total is not None and current is not None:
            filled = 20 * current // total if total else 20
            message = f"[{'#' * filled}{'-' * (20 - filled)}] {current}/{total} {message}"
        padding = max(0, self.width - len(message))
        self.stream.write(f"\r{message}{' ' * padding}")
        self.stream.flush()
        self.width = len(message)

    def finish(self) -> None:
        if self.width:
            self.stream.write("\n")
            self.stream.flush()


def write_report(
    reports: list[PlanReport], output_format: str, stream: TextIO, *, filtered: bool = False
) -> None:
    if output_format == "json":
        json.dump([asdict(report) for report in reports], stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    elif output_format == "csv":
        writer = csv.DictWriter(stream, fieldnames=[field.name for field in fields(PlanReport)])
        writer.writeheader()
        for report in reports:
            row = asdict(report)
            row["other_outcomes"] = json.dumps(report.other_outcomes, ensure_ascii=False)
            writer.writerow(row)
    else:
        if not reports:
            if filtered:
                stream.write("Nenhum plano de testes Active corresponde ao filtro.\n")
            else:
                stream.write("Nenhum plano de testes Active encontrado.\n")
            return
        rows = [
            [
                str(report.plan_id),
                " ".join(report.plan_name.split()),
                f"{report.completion_percent:.2f}%",
                str(report.total),
                str(report.executed),
                str(report.not_executed),
                str(report.passed),
                str(report.failed),
                str(report.not_applicable),
                str(report.other),
            ]
            for report in reports
        ]
        headers = [
            "ID", "Plano", "Conclusao", "Total", "Executados",
            "Nao executados", "Passed", "Failed", "Not Applicable", "Outros",
        ]
        widths = [max(len(row[i]) for row in [headers, *rows]) for i in range(len(headers))]
        for row in [headers, ["-" * width for width in widths], *rows]:
            stream.write(" | ".join(cell.ljust(width) for cell, width in zip(row, widths)) + "\n")


def main() -> None:
    load_dotenv(dotenv_path=Path.cwd() / ".env", override=False)
    parser = argparse.ArgumentParser(
        description="Relatorio de pontos de teste dos planos Active do Azure DevOps."
    )
    parser.add_argument(
        "--organization", default=os.environ.get("AZURE_DEVOPS_ORGANIZATION"),
        help="Nome da organizacao (ou AZURE_DEVOPS_ORGANIZATION).",
    )
    parser.add_argument(
        "--project", default=os.environ.get("AZURE_DEVOPS_PROJECT"),
        help="Nome ou ID do projeto (ou AZURE_DEVOPS_PROJECT).",
    )
    parser.add_argument("--format", choices=("table", "json", "csv"), default="table")
    parser.add_argument("--output", help="Arquivo de saida UTF-8; padrao: terminal.")
    parser.add_argument(
        "--contains", help="Filtra titulos que contem o texto, sem diferenciar maiusculas."
    )
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument(
        "--limit", type=int, nargs="?", const=3, default=3,
        help="Quantidade de planos Active mais recentes (padrao: 3).",
    )
    selection.add_argument(
        "--all", action="store_true", help="Consulta todos os planos Active na ordem da API.",
    )
    args = parser.parse_args()
    if args.limit is not None and args.limit <= 0:
        parser.error("--limit deve ser um inteiro positivo.")
    if args.contains is not None and not args.contains.strip():
        parser.error("--contains deve ser um texto nao vazio.")
    if not args.organization or not args.project:
        parser.error("Configure a organizacao e o projeto por argumentos ou ambiente.")
    pat = os.environ.get("AZURE_DEVOPS_PAT", "")
    if not pat.strip():
        parser.error("Configure AZURE_DEVOPS_PAT com um PAT de leitura de testes.")

    display = ProgressDisplay(sys.stderr) if sys.stderr.isatty() else None
    try:
        try:
            reports = AzureDevOpsClient(args.organization, args.project, pat).reports(
                limit=None if args.all else args.limit,
                contains=args.contains,
                progress=display.update if display else None,
            )
        finally:
            if display:
                display.finish()
        if args.output:
            with open(args.output, "w", encoding="utf-8", newline="") as stream:
                write_report(reports, args.format, stream, filtered=args.contains is not None)
        else:
            write_report(reports, args.format, sys.stdout, filtered=args.contains is not None)
    except (ReportError, OSError) as exc:
        parser.exit(1, f"Erro: {exc}\n")
