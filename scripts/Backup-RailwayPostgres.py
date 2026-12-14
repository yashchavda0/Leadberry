"""Create a local custom-format backup using PostgreSQL client tools."""

import argparse
from datetime import datetime, timezone
import getpass
import os
from pathlib import Path
import shutil
import subprocess
import sys
from urllib.parse import parse_qsl, unquote, urlsplit
from uuid import uuid4


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--connection-url", action="store_true", help="Securely prompt for a PostgreSQL connection URL")
    parser.add_argument("--host", help="Railway public PostgreSQL proxy host")
    parser.add_argument("--port", type=int, help="Railway public proxy port")
    parser.add_argument("--database", default="railway")
    parser.add_argument("--username", default="postgres", help="Use an administrator for a complete backup")
    parser.add_argument("--bin-dir", type=Path, help="Directory containing pg_dump and pg_restore")
    parser.add_argument("--docker", action="store_true", help="Run PostgreSQL client tools in a temporary Docker container")
    parser.add_argument("--docker-image", default="postgres:17", help="Client image; use the Railway server major version or newer")
    parser.add_argument("--output-dir", type=Path, default=Path(__file__).resolve().parents[1] / "backups")
    arguments = parser.parse_args()
    if arguments.connection_url:
        if arguments.host or arguments.port is not None:
            parser.error("Use --connection-url or --host/--port, not both")
    elif not arguments.host or arguments.port is None or not 1 <= arguments.port <= 65535:
        parser.error("Supply --connection-url or --host and a --port between 1 and 65535")

    tools = {}
    if arguments.docker:
        if arguments.bin_dir:
            parser.error("Use --docker or --bin-dir, not both")
        docker = shutil.which("docker")
        if not docker:
            parser.error("Docker was not found. Install and start Docker Desktop.")
        tools.update(pg_dump="pg_dump", pg_restore="pg_restore")
    else:
        for name in ("pg_dump", "pg_restore"):
            executable = name + (".exe" if os.name == "nt" else "")
            candidate = str(arguments.bin_dir / executable) if arguments.bin_dir else shutil.which(executable)
            if not candidate or not Path(candidate).is_file():
                parser.error(f"Cannot find {executable}. Use --docker or install PostgreSQL client tools.")
            tools[name] = candidate

    environment = os.environ.copy()
    environment.update(
        PGCONNECT_TIMEOUT="15",
        PGAPPNAME="leadberry-backup",
    )
    environment.setdefault("PGSSLMODE", "require")
    if arguments.connection_url:
        connection_url = getpass.getpass("Railway public PostgreSQL connection URL: ").strip()
        connection_url = connection_url.replace("postgresql+psycopg://", "postgresql://", 1)
        try:
            parsed = urlsplit(connection_url)
            valid = (
                parsed.scheme in {"postgres", "postgresql"}
                and parsed.hostname
                and parsed.username
                and parsed.password
                and parsed.path not in {"", "/"}
                and not parsed.fragment
                and (parsed.port is None or 1 <= parsed.port <= 65535)
            )
        except ValueError:
            valid = False
        if not valid:
            parser.error("URL must include a PostgreSQL scheme, host, user, password, and database")
        for key in ("PGHOST", "PGHOSTADDR", "PGPORT", "PGUSER", "PGPASSWORD", "PGSERVICE"):
            environment.pop(key, None)
        environment.update(
            PGHOST=parsed.hostname,
            PGPORT=str(parsed.port or 5432),
            PGDATABASE=unquote(parsed.path[1:]),
            PGUSER=unquote(parsed.username),
            PGPASSWORD=unquote(parsed.password),
        )
        url_options = {
            "sslmode": "PGSSLMODE",
            "sslrootcert": "PGSSLROOTCERT",
            "sslcert": "PGSSLCERT",
            "sslkey": "PGSSLKEY",
            "connect_timeout": "PGCONNECT_TIMEOUT",
            "application_name": "PGAPPNAME",
            "channel_binding": "PGCHANNELBINDING",
            "target_session_attrs": "PGTARGETSESSIONATTRS",
            "options": "PGOPTIONS",
        }
        for key, value in parse_qsl(parsed.query, keep_blank_values=True):
            if key not in url_options:
                parser.error("The URL contains an unsupported connection parameter")
            environment[url_options[key]] = value
    else:
        environment.update(
            PGHOST=arguments.host,
            PGPORT=str(arguments.port),
            PGDATABASE=arguments.database,
            PGUSER=arguments.username,
        )
        if not environment.get("PGPASSWORD"):
            environment["PGPASSWORD"] = getpass.getpass("Railway PostgreSQL password: ")
        if not environment["PGPASSWORD"]:
            parser.error("A database password is required")

    arguments.output_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    destination = arguments.output_dir / f"railway-{timestamp}-{uuid4().hex[:8]}.dump"
    partial = destination.with_suffix(".dump.partial")
    prefix = []
    archive_path = str(partial)
    if arguments.docker:
        prefix = [
            docker, "run", "--rm",
            "--mount", f"type=bind,source={arguments.output_dir.resolve()},target=/backup",
        ]
        for key in (
            "PGHOST", "PGPORT", "PGDATABASE", "PGUSER", "PGPASSWORD",
            "PGSSLMODE", "PGCONNECT_TIMEOUT", "PGAPPNAME",
            "PGSSLROOTCERT", "PGSSLCERT", "PGSSLKEY", "PGCHANNELBINDING",
            "PGTARGETSESSIONATTRS", "PGOPTIONS",
        ):
            if key in environment:
                prefix.extend(["--env", key])
        prefix.append(arguments.docker_image)
        archive_path = f"/backup/{partial.name}"
    try:
        subprocess.run(
            prefix + [tools["pg_dump"], "--format=custom", "--no-password", "--file", archive_path],
            env=environment,
            check=True,
        )
        subprocess.run(
            prefix + [tools["pg_restore"], "--list", archive_path],
            env=environment,
            stdout=subprocess.DEVNULL,
            check=True,
        )
        partial.rename(destination)
    except (OSError, subprocess.CalledProcessError, KeyboardInterrupt):
        partial.unlink(missing_ok=True)
        print("Backup failed; no completed backup was created.", file=sys.stderr)
        return 1
    finally:
        environment.pop("PGPASSWORD", None)
        environment.pop("PGDATABASE", None)

    print(f"Backup created: {destination} ({destination.stat().st_size:,} bytes)")
    print("Archive listing checked. Test a restore into a separate database before relying on it.")
    print("Includes database schema and data, not cluster roles, passwords, or Railway files/variables.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())