set dotenv-load

default:
    @just --list

style:
    ruff check backend && ruff format --check backend

type:
    ty check backend

test:
    python3 -m unittest discover -s backend -v

format:
    ruff check backend --fix && ruff format backend

frontend:
    npm run lint && npm run typecheck

check-migrations:
    PYTHONPATH=backend python3 -m scripts.check_migrations

check-queue:
    PYTHONPATH=backend python3 -m scripts.check_queue

smoke:
    PYTHONPATH=backend python3 -m scripts.smoke

init:
    test ! -e .env && (umask 077; sed "s/^POSTGRES_PASSWORD=$/POSTGRES_PASSWORD=$(openssl rand -hex 24)/" .env.example > .env)

up:
    docker compose up -d --build --wait

down:
    docker compose down

logs:
    docker compose logs -f api worker

stats:
    docker compose exec -T db psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" < backend/sql/stats.sql
    docker stats --no-stream

backup:
    docker compose exec -T db pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc > cluster.dump

restore:
    docker compose --profile restore up -d --force-recreate --wait restore
    docker compose --profile restore exec -T restore pg_restore --no-owner -e -U "$POSTGRES_USER" -d "$POSTGRES_DB" < cluster.dump
    for service in db restore; do docker compose --profile restore exec -T "$service" psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" < backend/sql/digest.sql; done

plans:
    docker compose --profile restore exec -T restore psql -X -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v claim="$(cat backend/sql/claim.sql)" < backend/sql/plans.sql

client:
    PYTHONPATH=backend python3 -c 'import api,json; print(json.dumps(api.app.openapi()))' > frontend/openapi.json
    npx orval --config frontend/orval.config.ts

trial:
    docker compose --profile restore up -d --wait restore
    docker compose --profile restore exec -T restore dropdb -U "$POSTGRES_USER" --if-exists trial
    docker compose --profile restore exec -T restore createdb -U "$POSTGRES_USER" trial
    docker compose --profile restore run --build --rm --no-deps trial
