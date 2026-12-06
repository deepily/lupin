"""The daily check's Dart test-code forms."""
import pytest

from lupin_mcp import duplicate_check_daily as daily


@pytest.mark.parametrize( "path", [ "lib/a_test.dart", "test/a.dart", "pkg/test/x/a.dart", "integration_test/a.dart" ] )
def test_each_dart_test_form_is_test_code( path ):
    assert daily.is_test_code( path, "f" ) is True


@pytest.mark.parametrize( "path", [ "lib/a.dart", "lib/test.dart", "lib/testing/a.dart", "src/lupin_app/static/js/test/experimental-tts.js", "pkg/test/a.py", "integration_test/a.ts" ] )
def test_a_dart_test_form_does_not_reach_other_names_or_other_languages( path ):
    assert daily.is_test_code( path, "f" ) is False
