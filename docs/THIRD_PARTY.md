# Third-party components and distribution

Reviewed baseline: Twiggy Genie Commit 005 (`524c3f9feb2c3236cea504a188266458fa5b5ddd`), 22 December 2026.

## Submission scope

The reviewed source-only submission contains project source, documentation, tests, Docker build recipes and dependency locks. Its 28-file Git export contains no prebuilt containers, wheels, vendored dependency directory, compiled executable, official dataset archive, database volume or local credentials. Dependency code is obtained separately from its publishers at build or installation time. This describes the reviewed export, not future commits or full repository history.

Do not upload image tarballs, database backups, the official dataset, local security evidence, private keys, tokens or dependency caches. Do not distribute prebuilt images unless their exact shipped contents and redistribution requirements have been reviewed. This document does not grant a licence to the project's own source code. The project owner must confirm rights to contributed code and the competition's publication and licence terms.

## Build inputs and attribution

- [Docker Hardened Images](https://docs.docker.com/dhi/) supplies the pinned Python runtime and time-zone build input. Docker documents its open-source image catalogue under Apache-2.0; individual components retain their respective terms.
- [Docker Official Python Image](https://hub.docker.com/_/python) supplies the pinned dependency builder and development interpreter. Python upstream licence: [PSF licence](https://docs.python.org/3/license.html).
- [PostgreSQL](https://www.postgresql.org/about/licence/) uses the PostgreSQL License; its Alpine image includes additional separately licensed components. The database image is derived from the pinned upstream image by the project's build recipe.
- [Psycopg 3](https://github.com/psycopg/psycopg) is used by the API and loader. The inspected package metadata declares LGPL-3.0-only for both psycopg and psycopg-binary. See the [upstream licence](https://github.com/psycopg/psycopg/blob/master/LICENSE.txt) and [LGPL-3.0-only](https://spdx.org/licenses/LGPL-3.0-only.html). The binary wheel also contains native libraries; their terms require separate assessment for binary redistribution.
- [FastAPI](https://fastapi.tiangolo.com/) provides OpenAPI and the optional Swagger interface. Its default documentation assets can be obtained from a CDN ([asset documentation](https://fastapi.tiangolo.com/how-to/custom-docs-ui-assets/)). The project API Explorer is included as source; no vendored Swagger distribution appears in the reviewed export.
- The official India AI Open dataset is an external input. Follow the organiser's permitted use and download instructions in [dataset setup](DATASET.md); do not infer a licence to redistribute it.

A clean build requires registry and PyPI access. Authenticate to the DHI registry using your own Docker account with `docker login dhi.io` if needed ([DHI setup](https://docs.docker.com/dhi/how-to/use/)). Never store or share login credentials in the repository. See [catalogue setup](CATALOGUE.md) for the build and test commands.

### Pinned build images

- `backend/Catalogue.Dockerfile`: `dhi.io/python@sha256:e8b15da44d5789e5279111aff9425be1e33c560caebc1251cb95675ccc692683`, `docker.io/library/python@sha256:126f2210ebec7ff8255c04c07ffe01d28b3bbce1bad53db9eb07291d26515b42`, `dhi.io/python@sha256:f619b33027635327af5d8f764f573a41bc6bcbb3e6f2e48a8ee2d62f203786e1`
- `backend/Dockerfile`: `docker.io/library/python@sha256:239247b4474bd06f64928957080b8b3f0e6b889288c1d1c9cbe77ad489628254`
- `backend/catalogue/Postgres.Dockerfile`: `docker.io/library/postgres@sha256:84962f84a57fd2e6333de040999ad81cb6497e10bbf428579955fec06c5db325`

### Runtime Python dependencies

The exact CPython 3.15 musl wheel versions and hashes are in `backend/runtime-musl.lock`. The declarations below are from the preserved SPDX inventory for the tested API image, matched to the lock by package and version. They are not independent file-level licence conclusions and do not replace the publishers' full notices. Development dependencies are separately pinned in the Linux AMD64 and Windows locks.

| Distribution | Version | Recorded declaration | Publisher source |
|---|---|---|---|
| annotated-doc | 0.0.7 | MIT | [PyPI](https://pypi.org/project/annotated-doc/0.0.7/) |
| annotated-types | 0.8.0 | MIT | [PyPI](https://pypi.org/project/annotated-types/0.8.0/) |
| anyio | 4.16.0 | MIT | [PyPI](https://pypi.org/project/anyio/4.16.0/) |
| click | 8.5.1 | BSD-3-Clause | [PyPI](https://pypi.org/project/click/8.5.1/) |
| fastapi | 0.168.4 | MIT | [PyPI](https://pypi.org/project/fastapi/0.168.4/) |
| h11 | 0.16.0 | MIT | [PyPI](https://pypi.org/project/h11/0.16.0/) |
| idna | 3.22 | BSD-3-Clause | [PyPI](https://pypi.org/project/idna/3.22/) |
| opentelemetry-api | 1.46.2 | Apache-2.0 | [PyPI](https://pypi.org/project/opentelemetry-api/1.46.2/) |
| psycopg | 3.3.10 | LGPL-3.0-only | [PyPI](https://pypi.org/project/psycopg/3.3.10/) |
| psycopg-binary | 3.3.10 | LGPL-3.0-only | [PyPI](https://pypi.org/project/psycopg-binary/3.3.10/) |
| pydantic | 2.14.4 | MIT | [PyPI](https://pypi.org/project/pydantic/2.14.4/) |
| pydantic-core | 2.50.5 | MIT | [PyPI](https://pypi.org/project/pydantic-core/2.50.5/) |
| starlette | 1.11.2 | BSD-3-Clause | [PyPI](https://pypi.org/project/starlette/1.11.2/) |
| typing-extensions | 4.16.0 | PSF-2.0 | [PyPI](https://pypi.org/project/typing-extensions/4.16.0/) |
| typing-inspection | 0.4.5 | MIT | [PyPI](https://pypi.org/project/typing-inspection/0.4.5/) |
| uvicorn | 0.58.0 | BSD-3-Clause | [PyPI](https://pypi.org/project/uvicorn/0.58.0/) |

## Container licence policy findings

Docker Scout 1.30.0 evaluated the hardened images at Grade A (94%) with six of seven policies passing. The default no-copyleft policy failed for both. It flags licence categories, which is distinct from a finding of vulnerability or proven licence infringement. See [Scout policy definitions](https://docs.docker.com/scout/policy/). No policy exception or suppression has been added.

The tables list all copyleft matches in that assessment, grouped by name and version. Labels are scanner matches, not conclusions on the terms of each file. Alternate declarations must not be interpreted as permission to choose a preferred licence.

### API (12 policy entries; 9 package identifiers)
Image index: `sha256:97681742e66fad050d0f2865aba263a3f284bb488fd8502d61a9ac3a349c56c6`

AMD64 manifest: `sha256:97833c526ff127909cd9e5f7c3f13a06bc03a11664e3226880a3f753de28ceec`

| Package | Version | Scout licence matches |
|---|---|---|
| alpine-baselayout-data | 3.7.2-r1 | GPL-2.0-only |
| ca-certificates-bundle | 20261020-r0 | MPL-2.0 |
| gdbm | 1.26-r0 | GPL-3.0-or-later |
| libgcc | 15.2.0-r7 | GPL-2.0-or-later, LGPL-2.1-or-later |
| libstdc++ | 15.2.0-r7 | GPL-2.0-or-later, LGPL-2.1-or-later |
| readline | 8.3.3-r1 | GPL-3.0-or-later |
| xz-libs | 5.8.5-r0 | GPL-2.0-or-later, LGPL-2.1-or-later |
| psycopg-binary | 3.3.10 | LGPL-3.0-only |
| psycopg | 3.3.10 | LGPL-3.0-only |
### PostgreSQL (24 policy entries; 21 package identifiers)
Image index: `sha256:b5752af98e107997141f8972b6b85059f1dabb796572ff0bbb93b864b4b68e8c`

AMD64 manifest: `sha256:e311a17f4f411bf29dfa939f04af6e337c797bc14926b7fc5c94debd651730e8`

| Package | Version | Scout licence matches |
|---|---|---|
| alpine-baselayout-data | 3.8.0-r0 | GPL-2.0-only |
| alpine-baselayout | 3.8.0-r0 | GPL-2.0-only |
| apk-tools | 3.0.12-r0 | GPL-2.0-only |
| bash | 5.3.9-r2 | GPL-3.0-or-later |
| busybox-binsh | 1.38.0-r9 | GPL-2.0-only |
| busybox | 1.38.0-r9 | GPL-2.0-only |
| ca-certificates-bundle | 20261020-r0 | MPL-2.0 |
| gdbm | 1.26-r0 | GPL-3.0-or-later |
| keyutils-libs | 1.6.3-r4 | GPL-2.0-or-later |
| libapk | 3.0.12-r0 | GPL-2.0-only |
| libcom_err | 1.47.4-r0 | GPL-2.0-or-later |
| libgcc | 15.2.0-r9 | GPL-2.0-or-later, LGPL-2.1-or-later |
| libstdc++ | 15.2.0-r9 | LGPL-2.1-or-later, GPL-2.0-or-later |
| lz4-libs | 1.10.0-r1 | GPL-2.0-or-later |
| musl-utils | 1.2.6-r7 | GPL-2.0-or-later |
| readline | 8.3.3-r1 | GPL-3.0-or-later |
| scanelf | 1.3.11-r0 | GPL-2.0-only |
| ssl_client | 1.38.0-r9 | GPL-2.0-only |
| xz-libs | 5.8.5-r0 | GPL-2.0-or-later, LGPL-2.1-or-later |
| zstd-libs | 1.6.0-r1 | GPL-2.0-or-later |
| zstd | 1.6.0-r1 | GPL-2.0-or-later |

## Redistribution gate

For this source-only scope, the reference-only dependency locks and build recipes do not themselves deliver the scanned OS packages or Python wheels. This limits the distribution payload; it is not a blanket legal determination about linking, reused source, the competition terms or future releases.

Before making any container or bundled wheel available to others, verify the exact file-level copyright notices, applicable licence texts, source availability and required relinking or source-delivery rights. Examples include the GNU GPL and LGPL terms and the executable-distribution provisions of [MPL 2.0](https://www.mozilla.org/en-US/MPL/2.0/). Reconcile missing SPDX declarations and native libraries, and preserve corresponding notices and source as required for the exact binaries. Do not treat a base-image catalogue licence as a substitute for component terms.

## Security evidence scope

The local SEC-34-R02 scan of the exact two tested image manifests reported zero critical, high, medium and low findings, with exit code 0 for each. SBOM and provenance policy checks passed in SEC-31-R01. These are dated scanner results, not assurances against undiscovered flaws. The default no-copyleft policy remains failed at Grade A (94%). Published-image signature verification and permission to redistribute containers are not established by this document. Re-evaluate the final release artifacts.

References: [SPDX licence list](https://spdx.org/licenses/), [GitHub repository licensing guidance](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/licensing-a-repository).
