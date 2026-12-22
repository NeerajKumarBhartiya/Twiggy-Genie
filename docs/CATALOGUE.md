# Local catalogue API

Use Python 3.11 on the host, Docker Compose with SBOM and provenance support with Linux AMD64 support, and the official v1 archive in data/twiggy_genie_v1.zip. See [dataset setup](DATASET.md).
Run from the project root. The host runs the standard-library checks. Docker runs the API and database. Use a local Docker engine and reserve port 8000 for this project.

    python scripts/catalogue_dev.py --verify-restart

The command runs the existing tests, builds the local images, runs the API tests, starts PostgreSQL, imports or verifies the catalogue, and starts the API. The optional restart check recreates the database container once without reseeding. The API may briefly be unavailable. Both services remain running. For subsequent starts omit --verify-restart.

Open the [API Explorer](http://127.0.0.1:8000/docs). Selecting an endpoint or resetting its example runs a read-only request. After editing filters, select **Run request**. Enter prices in rupees with up to two decimal places. The Explorer converts them to integer paise.

Preview shows the current page of results. JSON shows the full response for that request. Schema describes a successful response. Under **Resources**, use [Swagger UI](http://127.0.0.1:8000/swagger) for interactive documentation or [OpenAPI JSON](http://127.0.0.1:8000/openapi.json) for the machine-readable API definition.

Example requests

- /health
- /restaurants?city=Bengaluru&cuisine=South%20Indian
- /restaurants/R001/menu?diet=veg
- /dishes?city=Bengaluru&diet=jain&avoid=gluten&avoid=tree_nut&max_unit_paise=35000&limit=100
- /dishes?city=Delhi&q=biryani&min_spice=1&max_spice=4

Use limit and offset for pagination. Only open restaurants appear by default. The listing accepts open_only=false. A closed restaurant returns an empty menu. Unknown IDs return HTTP 404. Invalid filters return 422. Dish search matches a literal substring. Diet values are veg, jain, eggetarian and nonveg. The last permits all categories. Repeat avoid for each excluded allergen. Prices are per dish in paise, before fees. These public catalogue filters do not apply a signed-in profile or authorize checkout. Descriptions are excluded.

## Catalogue runtime

The API and loader use a Python 3.15 Alpine image for Linux AMD64.
The build checks wheel hashes in `backend/runtime-musl.lock` and installs
offline. The loader mounts the bootstrap module, schema and data archive
read-only. The API uses the code built into the image. Rerun the start
command after editing the API or Explorer.

Host checks and the separate development test image still use Python 3.11.
The development lock targets glibc. Keep the Alpine lock separate and
verify its native wheels for CPython 3.15 on musl when updating packages.
The first build requires access to Docker Hub, dhi.io and PyPI.

Compose requests an SBOM and maximum-mode provenance for the database
and catalogue builds. Check actual image digests, attestations, signatures,
licences and scan results separately before release.

## Local data

Use the project name twiggy-catalogue only for this development setup. The named volume twiggy-catalogue_pgdata holds the data. Preserve both credential files under the ignored local/catalogue-secrets directory. They are for this local database only. The loader uses administrative credentials. The API receives only the reader secret. Database port 5432 is not published. Only the API is bound to the host loopback interface. The development database image still requires security review before deployment.

    python scripts/catalogue_dev.py --stop

Stopping retains the volume and credentials. For troubleshooting use docker compose -f compose.catalogue.yaml ps and docker compose -f compose.catalogue.yaml logs api db. Do not share secrets or raw environment dumps.
