"""Unit tests for the pydub warning filter."""

import warnings

from cosa.utils.warning_filters import ignore_pydub_invalid_escape

BAD_SOURCE = "x = '\\('\n"


def _compile_warnings( filename ):
    with warnings.catch_warnings( record=True ) as caught:
        warnings.simplefilter( "always" )
        ignore_pydub_invalid_escape()
        compile( BAD_SOURCE, filename, "exec" )
    return [ w for w in caught if issubclass( w.category, SyntaxWarning ) ]


def test_pydub_utils_warning_is_silenced():
    assert _compile_warnings( "/opt/venv/lib/python3.13/site-packages/pydub/utils.py" ) == []


def test_other_modules_still_warn():
    """Positive control: the filter is scoped, not global."""
    assert len( _compile_warnings( "/opt/venv/lib/python3.13/site-packages/other/utils.py" ) ) == 1


def test_other_pydub_modules_still_warn():
    assert len( _compile_warnings( "/opt/venv/lib/python3.13/site-packages/pydub/silence.py" ) ) == 1
