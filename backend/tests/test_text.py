"""Job-title cleaning: emoji/symbol stripping."""

from app.services.jobsources.base import JobPosting
from app.services.text import clean_title


class TestCleanTitle:
    def test_strips_emoji_everywhere(self) -> None:
        assert clean_title("🚀 Senior Engineer | Remote 🌍") == (
            "Senior Engineer | Remote"
        )
        assert clean_title("💻 Software Engineer ☁️") == "Software Engineer"

    def test_preserves_interior_separators_and_symbols(self) -> None:
        assert clean_title("Staff Engineer • Platform") == "Staff Engineer • Platform"
        assert clean_title("C++ Developer") == "C++ Developer"
        assert clean_title("Forward Deployed Engineer → Client") == (
            "Forward Deployed Engineer → Client"
        )

    def test_trims_edge_junk_left_by_emoji(self) -> None:
        assert clean_title("🚀· Senior Engineer ·🚀") == "Senior Engineer"
        assert clean_title("  -- Engineer --  ") == "Engineer"

    def test_collapses_whitespace(self) -> None:
        assert clean_title("Senior   Engineer\n(Remote)") == "Senior Engineer (Remote)"

    def test_empty_and_none(self) -> None:
        assert clean_title("") == ""
        assert clean_title(None) == ""
        assert clean_title("   ") == ""


class TestJobPostingCleanTitle:
    def test_post_init_cleans_title(self) -> None:
        posting = JobPosting(
            external_id="1",
            title="🚀 Data Scientist 🎯",
            url="https://example.com/job/1",
        )
        assert posting.title == "Data Scientist"
