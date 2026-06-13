.PHONY: build up down test logs clean shell

build:
	docker compose build

up:
	docker compose up -d

down:
	docker compose down

up-dashboard:
	docker compose --profile dashboard up -d

test:
	docker compose run --rm app python -m pytest tests/ -v --tb=short

logs:
	docker compose logs -f app

shell:
	docker compose exec app bash

clean:
	docker compose down -v
	rm -rf data/ exports/
	echo "Cleaned volumes and local data."
