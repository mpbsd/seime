from pathlib import Path

import pytest

# Real sample PDFs are kept out of the repository (they contain personal data).
# Put them in tests/data/ or point SEIME_SAMPLES at a directory to run the
# integration tests.
import os

SAMPLES = Path(os.environ.get("SEIME_SAMPLES", Path(__file__).parent / "data"))


def sample(pattern: str) -> list[Path]:
    return sorted(SAMPLES.glob(pattern)) if SAMPLES.is_dir() else []


@pytest.fixture
def employees_pdf():
    found = sample("Relatorio_servidores*.pdf")
    if not found:
        pytest.skip("sample staff report not available")
    return found[0]


@pytest.fixture
def attendance_pdfs():
    found = sample("SEI_*Lista_de_Presenca*.pdf")
    if not found:
        pytest.skip("sample attendance lists not available")
    return found
