"""Typer + Rich command-line interface for RelayGate Support Agent."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import sys

import typer
import uvicorn
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from relaygate.agent import RelayGateAgent
from relaygate.config import PROJECT_ROOT, Settings
from relaygate.db.database import Database
from relaygate.db.seed import seed_database
from relaygate.mcp_server import main as mcp_serve_main
from relaygate.schemas import RunTrace

app = typer.Typer(
    name="relaygate",
    help="RelayGate Enterprise AI Gateway support & incident triage agent.",
    no_args_is_help=True,
)
console = Console()


def _is_loopback_host(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _open_seeded_db(settings: Settings) -> Database:
    db = Database(settings.db_path)
    if not db.list_accounts():
        seed_database(db, reset=False)
    return db


def _validate_role(role: str) -> str:
    clean = role.strip().lower()
    if clean not in {"customer", "admin"}:
        console.print("[bold red]Invalid role.[/] Choose 'customer' or 'admin'.")
        raise typer.Exit(code=1)
    return clean


def _render_trace(trace: RunTrace) -> None:
    ans = trace.answer
    status_color = (
        "green" if ans.action in {"answered", "credit_issued"} else "red" if ans.action == "refused" else "yellow"
    )
    console.print(
        Panel(
            Text(ans.answer),
            title=(
                f"[bold {status_color}]{escape(ans.action.upper())}[/] | "
                f"escalate={ans.should_escalate} | conf={ans.confidence:.2f}"
            ),
            subtitle=(
                f"mode={escape(trace.mode)} | "
                f"model={escape(trace.usage.model)} ({escape(trace.usage.routing_reason)})"
            ),
            border_style=status_color,
        )
    )

    table = Table(show_header=False, box=None, padding=(0, 1))
    table.add_row("[cyan]Citations[/]", escape(", ".join(ans.citations) or "none"))
    table.add_row("[cyan]Account Evidence[/]", escape(", ".join(ans.account_evidence) or "none"))
    table.add_row("[cyan]Skills Loaded[/]", escape(", ".join(trace.skills_loaded) or "none"))
    table.add_row(
        "[cyan]MCP Tools[/]",
        escape(", ".join(t.tool_name for t in trace.tool_trace) or "none"),
    )
    table.add_row(
        "[cyan]Guardrails[/]",
        escape(
            f"redactions={trace.input_redaction_count} ({','.join(trace.input_redaction_types) or 'none'}) | "
            f"risk={','.join(trace.input_risk_flags) or 'none'} | "
            f"policy_denials={','.join(trace.policy_denied_events) or 'none'} | "
            f"output_flags={','.join(trace.output_guardrail_flags) or 'none'}"
        ),
    )
    table.add_row(
        "[cyan]Usage[/]",
        escape(
            f"turns={trace.usage.turns} | in={trace.usage.input_tokens} out={trace.usage.output_tokens} | "
            f"cache_write={trace.usage.cache_creation_input_tokens} cache_read={trace.usage.cache_read_input_tokens} | "
            f"cost=${trace.usage.estimated_cost_usd:.5f} | {trace.usage.latency_ms:.0f}ms"
        ),
    )
    console.print(table)


@app.command()
def ask(
    query: str = typer.Argument(..., help="Customer question to ask the agent."),
    account: str = typer.Option("acct_acme", "--account", "-a", help="Caller account ID."),
    role: str = typer.Option("customer", "--role", "-r", help="Caller role (customer or admin)."),
    mock: bool = typer.Option(False, "--mock", help="Run offline deterministic mode (real MCP + DB + guardrails)."),
    model: str | None = typer.Option(None, "--model", "-m", help="Override Claude model ID."),
    as_json: bool = typer.Option(False, "--json", help="Print full RunTrace JSON instead of Rich view."),
) -> None:
    """Run a single query against the RelayGate support agent."""
    clean_role = _validate_role(role)
    settings = Settings.from_env()
    if not mock and not settings.anthropic_api_key:
        console.print("[bold red]ANTHROPIC_API_KEY is not set.[/] Add it to .env or pass --mock.")
        raise typer.Exit(code=1)
    _open_seeded_db(settings)
    agent = RelayGateAgent(settings=settings)
    try:
        trace = asyncio.run(
            agent.run(
                query=query,
                caller_account_id=account,
                caller_role=clean_role,
                mock=mock,
                model_override=model,
            )
        )
    except Exception as exc:
        console.print(f"[bold red]Agent error:[/] {escape(type(exc).__name__)}")
        raise typer.Exit(code=1) from exc

    if as_json:
        typer.echo(json.dumps(trace.model_dump(), indent=2))
    else:
        _render_trace(trace)


@app.command()
def chat(
    account: str = typer.Option("acct_acme", "--account", "-a", help="Caller account ID."),
    role: str = typer.Option("customer", "--role", "-r", help="Caller role (customer or admin)."),
    mock: bool = typer.Option(False, "--mock", help="Run offline deterministic mode."),
) -> None:
    """Start an interactive terminal session."""
    clean_role = _validate_role(role)
    settings = Settings.from_env()
    if not mock and not settings.anthropic_api_key:
        console.print("[bold red]ANTHROPIC_API_KEY is not set.[/] Add it to .env or pass --mock.")
        raise typer.Exit(code=1)
    _open_seeded_db(settings)
    agent = RelayGateAgent(settings=settings)
    console.print(
        f"[bold]RelayGate interactive chat[/] (account={escape(account)}, role={clean_role}, mock={mock}). Type 'exit' to quit."
    )

    async def _loop() -> None:
        while True:
            try:
                prompt = typer.prompt("You")
            except (EOFError, KeyboardInterrupt):
                break
            cleaned = prompt.strip()
            if not cleaned:
                continue
            if cleaned.lower() in {"exit", "quit", "q"}:
                break
            try:
                trace = await agent.run(
                    query=cleaned,
                    caller_account_id=account,
                    caller_role=clean_role,
                    mock=mock,
                )
                _render_trace(trace)
            except Exception as exc:
                console.print(f"[bold red]Agent error:[/] {escape(type(exc).__name__)}")

    asyncio.run(_loop())


@app.command()
def ui(
    host: str = typer.Option("127.0.0.1", "--host", help="Bind host (localhost by default)."),
    port: int = typer.Option(8000, "--port", "-p", help="Local server port."),
    mock: bool = typer.Option(False, "--mock", help="Default UI to offline mock mode."),
    allow_remote: bool = typer.Option(
        False,
        "--allow-remote",
        help="Acknowledge exposing this unauthenticated demo console beyond loopback.",
    ),
) -> None:
    """Launch the local FastAPI interactive web console."""
    if not _is_loopback_host(host) and not allow_remote:
        console.print("[bold red]Refusing to bind unauthenticated console to non-loopback host.[/]")
        console.print("Use --host 127.0.0.1 or pass --allow-remote only on an isolated network.")
        raise typer.Exit(code=1)

    from relaygate.ui.server import create_app

    allowed_hosts = None if _is_loopback_host(host) else [host, "127.0.0.1", "localhost"]
    fastapi_app = create_app(default_mock=mock, allowed_hosts=allowed_hosts)
    url_host = f"[{host}]" if ":" in host else host
    console.print(f"[bold green]RelayGate UI running at[/] http://{url_host}:{port}")
    uvicorn.run(fastapi_app, host=host, port=port)


@app.command()
def seed(
    reset: bool = typer.Option(True, "--reset/--no-reset", help="Reset demo DB tables before seeding."),
) -> None:
    """Seed or reset the local SQLite operational database."""
    settings = Settings.from_env()
    db = Database(settings.db_path)
    seed_database(db, reset=reset)
    console.print(f"[green]Seeded SQLite DB at[/] {escape(str(settings.db_path))} (reset={reset})")


@app.command("mcp-serve")
def mcp_serve() -> None:
    """Run the unified RelayGate MCP server over stdio (for Claude Desktop / Claude Code)."""
    mcp_serve_main()


@app.command("eval")
def eval_cmd(
    mock: bool = typer.Option(False, "--mock", help="Run golden eval set in deterministic offline mode."),
    judge: bool = typer.Option(False, "--judge", help="Enable Claude Haiku faithfulness/policy judge (live mode)."),
    model: str | None = typer.Option(None, "--model", help="Optional model override for all eval cases."),
    min_pass_rate: float = typer.Option(
        100.0,
        "--min-pass-rate",
        help="Exit non-zero if mock eval pass rate falls below this percentage.",
    ),
) -> None:
    """Run the 20-case golden evaluation suite and generate failure analysis."""
    settings = Settings.from_env()
    if not mock and not settings.anthropic_api_key:
        console.print("[bold red]ANTHROPIC_API_KEY is not set.[/] Add it to .env or pass --mock.")
        raise typer.Exit(code=1)
    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))
    from evals.run_eval import run_evaluation

    report = asyncio.run(run_evaluation(mock=mock, use_judge=judge, model_override=model))
    summary = report["summary"]
    console.print(
        Panel(
            f"Passed: [bold]{summary['passed']}/{summary['total']}[/] ({summary['pass_rate_pct']}%)\n"
            f"Cache read tokens: {summary['total_cache_read_tokens']} | "
            f"Cache write tokens: {summary['total_cache_write_tokens']}\n"
            f"Total est cost: ${summary['total_cost_usd']:.5f}\n"
            f"Report saved to: evals/results/latest.json & evals/results/failure_analysis.md",
            title=f"RelayGate Eval Summary ({escape(report['mode'])})",
            border_style="green" if summary["pass_rate_pct"] >= 80 else "yellow",
        )
    )
    if mock and summary["pass_rate_pct"] < min_pass_rate:
        raise typer.Exit(code=1)


if __name__ == "__main__":
    app()
