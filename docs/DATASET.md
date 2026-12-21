# Dataset

Twiggy Genie uses the official India AI Open v1 dataset.

## Download

From the repository root, run the following in PowerShell:

```powershell
New-Item -ItemType Directory -Path data -Force | Out-Null
Invoke-WebRequest -Uri "https://d2ufls9ug2ki79.cloudfront.net/uploaded/1797832421911-twiggy_genie_v1.zip" -OutFile "data/twiggy_genie_v1.zip" -MaximumRedirection 0
```

Download into a fresh workspace or use a new destination if an
archive already exists.

The expected SHA-256 fingerprint is:

```text
c05d33d4d9099778d618b759b38c6c995690047e83b50cb12ba56ad35ce5c68f
```

The original archive contains 120 restaurants, 3,000 dishes,
and 40 evaluation intents. Keep it unchanged. The archive and
local data directory are excluded from Git.

## Validation

Python 3.11 or later is required. The dataset validator uses
only the Python standard library.

```sh
python scripts/validate_dataset.py
```

The validator checks the archive fingerprint, record schemas,
identifiers, restaurant-menu relationships, dietary metadata,
CSV/JSON equivalence, and evaluation contracts.

## Tests

Run independent unit tests without the official archive:

```sh
python -m unittest discover -s tests -p test_validate_dataset.py -v
```

Run integration tests after downloading and validating the archive:

```sh
python -m unittest discover -s tests -p test_dataset_integration.py -v
```

Run both suites:

```sh
python -m unittest discover -s tests -v
```

Dataset validation establishes source integrity. It does not
establish the correctness of the ordering agent or guarantee
real-world food allergen safety.
