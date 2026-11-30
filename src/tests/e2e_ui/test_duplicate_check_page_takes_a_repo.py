"""
The duplicate check page names its repo and answers 404 for a repo with no job row.

Requires:
    - the test server on port 8000, restarted since the route took its `repo` parameter
"""
import pytest

from .conftest import BASE_URL


@pytest.mark.parametrize( "query", [ "", "?repo=lupin" ] )
def test_the_page_names_lupin_with_and_without_the_parameter( page, query ):
    response = page.goto( f"{BASE_URL}/app/duplicate-check{query}" )
    assert response.status == 200
    assert page.locator( "h1" ).inner_text().startswith( "Duplicate check: lupin " )


def test_a_second_repo_with_a_job_row_gets_its_own_page( page ):
    response = page.goto( f"{BASE_URL}/app/duplicate-check?repo=lupin-mobile" )
    assert response.status == 200
    assert page.locator( "h1" ).inner_text().startswith( "Duplicate check: lupin-mobile " )


def test_a_repo_with_no_job_row_is_404( page ):
    assert page.goto( f"{BASE_URL}/app/duplicate-check?repo=no-such-repo" ).status == 404
