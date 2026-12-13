.PHONY: run seed test docker clean

run: ## Lance le serveur sur http://127.0.0.1:8000
	python3 -m app

seed: ## Crée les données de démonstration fictives
	python3 -m app.seed

test: ## Lance toute la suite de tests
	python3 -m unittest discover -s tests -t . -v

docker: ## Construit et lance l'image Docker
	docker build -t tutorat-rdv .
	docker run --rm -p 8000:8000 -v tutorat-data:/data tutorat-rdv

clean: ## Supprime caches et base locale
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
	rm -f tutorat.db tutorat.db-wal tutorat.db-shm
