"""Typer app — entry point for all CLI commands."""

import logging
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from foliodash.config import Settings
from foliodash.db import create_all_tables, get_engine

app = typer.Typer(name="foliodash", help="Trading 212 → Google Sheets finance tracker")
console = Console()


def _setup_logging(verbose: bool, log_level: str) -> None:
    level = logging.DEBUG if verbose else getattr(logging, log_level.upper(), logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def _load_settings(env_file: str) -> Settings:
    return Settings(_env_file=env_file)


@app.command()
def sync(
    env_file: str = typer.Option(".env", "--env-file", help="Path to .env file"),
    verbose: bool = typer.Option(False, "--verbose", help="Enable debug logging"),
) -> None:
    """Fetch T212 API → store in SQLite."""
    settings = _load_settings(env_file)
    _setup_logging(verbose, settings.log_level)

    from foliodash.http_client import create_client
    from foliodash.services.sync_service import run_sync

    engine = get_engine(settings)
    create_all_tables(engine)

    with console.status("[bold green]Syncing Trading 212 data..."):
        client = create_client(
            api_key=settings.t212_api_key.get_secret_value(),
            base_url=settings.base_url,
        )
        try:
            result = run_sync(client, engine)
        finally:
            client.close()

    # Summary table
    table = Table(title="Sync Summary")
    table.add_column("Metric", style="cyan")
    table.add_column("Value", style="green")
    table.add_row("Account Cash", "✓" if result.account_cash_ok else "✗")
    table.add_row("Positions", str(result.positions_count))
    table.add_row("Transactions", str(result.new_transactions))
    table.add_row("Dividends", str(result.new_dividends))
    if result.total_value is not None:
        table.add_row("Total Value", f"£{result.total_value:,.2f}")
    console.print(table)

    if result.errors:
        console.print(f"\n[bold red]Errors ({len(result.errors)}):[/bold red]")
        for err in result.errors:
            console.print(f"  • {err}", style="red")
        raise typer.Exit(code=1)

    console.print("\n[bold green]Sync completed successfully![/bold green]")


@app.command()
def rollup(
    env_file: str = typer.Option(".env", "--env-file", help="Path to .env file"),
    verbose: bool = typer.Option(False, "--verbose", help="Enable debug logging"),
) -> None:
    """Recompute monthly_rollup table."""
    settings = _load_settings(env_file)
    _setup_logging(verbose, settings.log_level)

    from foliodash.services.rollup_service import compute_rollup

    engine = get_engine(settings)
    create_all_tables(engine)

    with console.status("[bold green]Computing monthly rollup..."):
        month_count = compute_rollup(engine, timezone=settings.timezone)

    console.print(f"\n[bold green]Rollup complete — {month_count} months computed.[/bold green]")


@app.command("sheets-push")
def sheets_push(
    env_file: str = typer.Option(".env", "--env-file", help="Path to .env file"),
    verbose: bool = typer.Option(False, "--verbose", help="Enable debug logging"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show what would be written"),
) -> None:
    """Push all T212_* tabs to Google Sheets."""
    settings = _load_settings(env_file)
    _setup_logging(verbose, settings.log_level)

    if not settings.sheet_id:
        console.print("[bold red]SHEET_ID is not configured in .env[/bold red]")
        raise typer.Exit(code=1)

    if (
        not settings.google_service_account_json
        or not Path(settings.google_service_account_json).exists()
    ):
        console.print(
            "[bold red]GOOGLE_SERVICE_ACCOUNT_JSON is not configured or file not found[/bold red]"
        )
        raise typer.Exit(code=1)

    from foliodash.services.sheets_service import push_to_sheets

    engine = get_engine(settings)
    create_all_tables(engine)

    with console.status("[bold green]Pushing to Google Sheets..."):
        errors = push_to_sheets(
            engine=engine,
            sheet_id=settings.sheet_id,
            service_account_json=str(settings.google_service_account_json),
            dry_run=dry_run,
        )

    if errors:
        console.print(f"\n[bold red]Errors ({len(errors)}):[/bold red]")
        for err in errors:
            console.print(f"  • {err}", style="red")
        raise typer.Exit(code=1)

    if dry_run:
        console.print("\n[bold yellow]Dry run complete — no data written.[/bold yellow]")
    else:
        console.print("\n[bold green]Sheets push completed successfully![/bold green]")


@app.command("sheets-push-data")
def sheets_push_data(
    env_file: str = typer.Option(".env", "--env-file", help="Path to .env file"),
    verbose: bool = typer.Option(False, "--verbose", help="Enable debug logging"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show what would be written"),
) -> None:
    """Push only T212 data tabs (T212_*, Spending) to Google Sheets."""
    _sheets_push_scoped(env_file, verbose, dry_run, scope="data")


@app.command("sheets-push-personal")
def sheets_push_personal(
    env_file: str = typer.Option(".env", "--env-file", help="Path to .env file"),
    verbose: bool = typer.Option(False, "--verbose", help="Enable debug logging"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show what would be written"),
    force: bool = typer.Option(False, "--force", help="Delete and recreate personal tabs"),
) -> None:
    """Push only personal tabs (Budget) to Google Sheets."""
    _sheets_push_scoped(env_file, verbose, dry_run, scope="personal", force=force)


def _sheets_push_scoped(
    env_file: str, verbose: bool, dry_run: bool, scope: str, force: bool = False
) -> None:
    """Shared logic for scoped sheets-push commands."""
    settings = _load_settings(env_file)
    _setup_logging(verbose, settings.log_level)

    if not settings.sheet_id:
        console.print("[bold red]SHEET_ID is not configured in .env[/bold red]")
        raise typer.Exit(code=1)

    if (
        not settings.google_service_account_json
        or not Path(settings.google_service_account_json).exists()
    ):
        console.print(
            "[bold red]GOOGLE_SERVICE_ACCOUNT_JSON is not configured or file not found[/bold red]"
        )
        raise typer.Exit(code=1)

    from foliodash.services.sheets_service import push_to_sheets

    engine = get_engine(settings)
    create_all_tables(engine)

    with console.status(f"[bold green]Pushing {scope} tabs to Google Sheets..."):
        errors = push_to_sheets(
            engine=engine,
            sheet_id=settings.sheet_id,
            service_account_json=str(settings.google_service_account_json),
            dry_run=dry_run,
            scope=scope,
            force=force,
        )

    if errors:
        console.print(f"\n[bold red]Errors ({len(errors)}):[/bold red]")
        for err in errors:
            console.print(f"  • {err}", style="red")
        raise typer.Exit(code=1)

    if dry_run:
        console.print("\n[bold yellow]Dry run complete — no data written.[/bold yellow]")
    else:
        console.print(f"\n[bold green]{scope.title()} tabs push completed![/bold green]")


@app.command("run-all")
def run_all(
    env_file: str = typer.Option(".env", "--env-file", help="Path to .env file"),
    verbose: bool = typer.Option(False, "--verbose", help="Enable debug logging"),
    dry_run: bool = typer.Option(False, "--dry-run", help="For sheets-push: dry run"),
) -> None:
    """Run sync → rollup → export (+ sheets-push if configured) in sequence."""
    try:
        sync(env_file=env_file, verbose=verbose)
        rollup(env_file=env_file, verbose=verbose)
        export(env_file=env_file, verbose=verbose, export_dir=None)

        settings = _load_settings(env_file)
        if settings.sheet_id and settings.google_service_account_json != Path(""):
            sheets_push(env_file=env_file, verbose=verbose, dry_run=dry_run)
        else:
            console.print("\n[dim]Skipping sheets-push (not configured)[/dim]")
    except SystemExit as e:
        if e.code != 0:
            console.print("\n[bold red]run-all stopped due to error.[/bold red]")
            raise typer.Exit(code=1) from None


@app.command()
def export(
    env_file: str = typer.Option(".env", "--env-file", help="Path to .env file"),
    verbose: bool = typer.Option(False, "--verbose", help="Enable debug logging"),
    export_dir: str | None = typer.Option(None, "--export-dir", help="Override export directory"),
) -> None:
    """Write CSVs to exports/ directory."""
    settings = _load_settings(env_file)
    _setup_logging(verbose, settings.log_level)

    from foliodash.services.export_service import export_all

    engine = get_engine(settings)
    create_all_tables(engine)

    out_dir = Path(export_dir) if export_dir else settings.export_dir

    with console.status("[bold green]Exporting CSVs..."):
        written = export_all(engine, out_dir)

    if written:
        console.print(f"\n[bold green]Exported {len(written)} files:[/bold green]")
        for f in written:
            console.print(f"  • {f}")
    else:
        console.print("\n[bold yellow]No data to export.[/bold yellow]")


@app.command("import-spending")
def import_spending(
    pdf_path: str = typer.Argument(help="Path to bank statement PDF"),
    env_file: str = typer.Option(".env", "--env-file", help="Path to .env file"),
    verbose: bool = typer.Option(False, "--verbose", help="Enable debug logging"),
) -> None:
    """Import spending transactions from a bank statement PDF."""
    settings = _load_settings(env_file)
    _setup_logging(verbose, settings.log_level)

    from foliodash.services.spending_service import import_spending_pdf

    pdf = Path(pdf_path)
    if not pdf.exists():
        console.print(f"[bold red]File not found: {pdf_path}[/bold red]")
        raise typer.Exit(code=1)

    engine = get_engine(settings)
    create_all_tables(engine)

    with console.status(f"[bold green]Importing {pdf.name}..."):
        result = import_spending_pdf(pdf, engine)

    table = Table(title=f"Import Summary — {pdf.name}")
    table.add_column("Metric", style="cyan")
    table.add_column("Value", style="green")
    table.add_row("Transactions", str(result.total_transactions))
    table.add_row("Income", f"£{result.income_total:,.2f}")
    table.add_row("Spending", f"£{result.spending_total:,.2f}")
    console.print(table)

    if result.errors:
        for err in result.errors:
            console.print(f"  • {err}", style="red")
        raise typer.Exit(code=1)

    console.print("\n[bold green]Import complete![/bold green]")


if __name__ == "__main__":
    app()
