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


def write_report(reports: list[PlanReport], output_format: str, stream: TextIO) -> None:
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
        "--limit", type=int,
        help="Quantidade de planos Active mais recentes, por data de criacao.",
    )
    args = parser.parse_args()
    if args.limit is not None and args.limit <= 0:
        parser.error("--limit deve ser um inteiro positivo.")
    if not args.organization or not args.project:
        parser.error("Configure a organizacao e o projeto por argumentos ou ambiente.")
    pat = os.environ.get("AZURE_DEVOPS_PAT", "")
    if not pat.strip():
        parser.error("Configure AZURE_DEVOPS_PAT com um PAT de leitura de testes.")

    try:
        reports = AzureDevOpsClient(args.organization, args.project, pat).reports(limit=args.limit)
        if args.output:
            with open(args.output, "w", encoding="utf-8", newline="") as stream:
                write_report(reports, args.format, stream)
        else:
            write_report(reports, args.format, sys.stdout)
    except (ReportError, OSError) as exc:
        parser.exit(1, f"Erro: {exc}\n")
