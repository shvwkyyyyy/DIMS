import json

import typer

from app.services import auth_service

cli = typer.Typer(help="DIMS — Distributed Inventory Management System CLI")


@cli.callback()
def main() -> None:
    """DIMS CLI root command."""


@cli.command("seed-admin")
def seed_admin(
    username: str = typer.Option("admin", help="Admin username"),
    email: str = typer.Option("admin@dims.local", help="Admin email"),
    password: str = typer.Option("admin123", help="Admin password"),
    full_name: str = typer.Option("System Administrator", help="Full name"),
) -> None:
    """Create the initial ADMIN account (idempotent; CLI-only bootstrap)."""
    user = auth_service.seed_admin(username, email, password, full_name)
    typer.echo(json.dumps(user.model_dump(mode="json"), indent=2))


if __name__ == "__main__":
    cli()
