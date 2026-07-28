# Convenience targets. Override any variable: make deploy SERVICE=my-app
SERVICE ?= private-app
REGION  ?= us-central1
PROJECT ?= $(shell gcloud config get-value project 2>/dev/null)
IMAGE   ?= $(SERVICE):local

.PHONY: help run docker-build docker-run deploy logs url describe grant destroy

help:
	@grep -E '^[a-z-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
	  awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'

run: ## Run locally with hot reload, no auth
	AUTH_MODE=none uvicorn app.main:app --reload --port 8080

docker-build: ## Build the container image locally
	docker build -t $(IMAGE) .

docker-run: docker-build ## Run the container locally on :8080
	docker run --rm -p 8080:8080 -e PORT=8080 -e AUTH_MODE=none $(IMAGE)

deploy: ## Deploy to Cloud Run from source
	./deploy.sh

logs: ## Tail the service logs
	gcloud beta run services logs tail $(SERVICE) --region $(REGION) --project $(PROJECT)

url: ## Print the service URL
	@gcloud run services describe $(SERVICE) --region $(REGION) \
	  --project $(PROJECT) --format='value(status.url)'

describe: ## Show full service config
	gcloud run services describe $(SERVICE) --region $(REGION) --project $(PROJECT)

grant: ## Grant a user access: make grant EMAIL=you@example.com
	gcloud beta run services add-iam-policy-binding $(SERVICE) \
	  --region $(REGION) --project $(PROJECT) \
	  --member "user:$(EMAIL)" --role "roles/run.invoker"
	gcloud beta run services add-iam-policy-binding $(SERVICE) \
	  --region $(REGION) --project $(PROJECT) \
	  --member "user:$(EMAIL)" --role "roles/iap.httpsResourceAccessor"

destroy: ## Delete the Cloud Run service
	gcloud run services delete $(SERVICE) --region $(REGION) --project $(PROJECT)
