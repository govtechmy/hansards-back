include .env
export

update-deps:
	python -m pip install --upgrade pip-tools pip wheel
	python -m piptools compile --upgrade --resolver backtracking -o requirements/main.txt pyproject.toml
	python -m piptools compile --extra dev --upgrade --resolver backtracking -o requirements/dev.txt pyproject.toml

init:
	rm -rf .tox
	python -m pip install --upgrade pip wheel
	python -m pip install --upgrade -r requirements/main.txt -r requirements/dev.txt -e .
	python -m pip check

update: update-deps init

build:
	docker buildx build --platform=linux/amd64 -t $(IMAGE_NAME) .
	docker tag $(IMAGE_NAME) $(REGISTRY_URL)/$(IMAGE_NAME)
	docker push $(REGISTRY_URL)/$(IMAGE_NAME)

.PHONY: update-deps init update build-docker
