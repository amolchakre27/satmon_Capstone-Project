.env:
	python3 -c "import secrets as s; t=s.token_urlsafe; a,b,c=t(16),t(16),t(16); \
	print(f'JWT_SECRET={t(48)}\nNEO4J_PASSWORD={t(16)}\nCLIENTS=simulator:{a}:ingestor,ops:{b}:operator,viewer:{c}:viewer\nSIM_CLIENT_SECRET={a}')" > .env

up: .env
	docker compose up --build -d

simulate:
	set -a; . ./.env; python3 simulator/simulate.py --fault-every 15

test:
	python -m pytest -q

down:
	docker compose down
