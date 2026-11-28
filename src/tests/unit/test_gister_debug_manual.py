#!/usr/bin/env python3
"""
Manual debug test for Gister XML parsing issue
"""

# Python path configured by src/tests/conftest.py

import pytest

from cosa.memory.gister import Gister
from tests.helpers.fake_database import fake_database


@pytest.fixture( autouse=True )
def no_server( monkeypatch ):
    """
    Keep the test off the database and the model server, under pytest only.

    Ensures:
        - the gist cache misses and stores nothing
        - every model client returns one fixed gist response
    """
    class CannedClient:
        def run( self, prompt, **kwargs ): return "<response><gist>a canned gist</gist></response>"

    monkeypatch.setattr( "cosa.agents.llm_client_factory.LlmClientFactory.get_client", lambda self, *args, **kwargs: CannedClient() )
    for store in fake_database( monkeypatch ):
        store.fake( "cosa.memory.gist_cache_table.GistCacheTable.get_cached_gist", result=None )
        store.fake( "cosa.memory.gist_cache_table.GistCacheTable.cache_gist", result=None )
        yield store


def test_gister_manually():
    """Test Gister with the exact strings that were causing errors"""

    print("=" * 80)
    print("MANUAL GISTER DEBUG TEST")
    print("=" * 80)

    # Initialize with debug and verbose flags
    print("Initializing Gister with debug=True, verbose=True...")
    gister = Gister(debug=True, verbose=True)

    # The exact test strings from our earlier debug
    test_strings = [
        "State monitoring test job 1",  # This one worked
        "State monitoring test job 2",  # This one failed
        "State monitoring test job 3"   # This one also failed
    ]

    results = []

    for i, test_string in enumerate(test_strings, 1):
        print(f"\n{'='*60}")
        print(f"TEST {i}: Processing '{test_string}'")
        print(f"{'='*60}")

        try:
            print(f"\n[MANUAL TEST] Calling gister.get_gist('{test_string}')")
            result = gister.get_gist(test_string)
            print(f"\n[MANUAL TEST] ✅ SUCCESS: Got result: '{result}'")
            results.append((test_string, "SUCCESS", result))

        except Exception as e:
            print(f"\n[MANUAL TEST] ❌ ERROR: {str(e)}")
            print(f"[MANUAL TEST] Exception type: {type(e).__name__}")

            # Print full traceback for debugging
            import traceback
            traceback.print_exc()

            results.append((test_string, "ERROR", str(e)))

    # Summary
    print(f"\n{'='*80}")
    print("MANUAL GISTER TEST SUMMARY")
    print(f"{'='*80}")

    for i, (test_string, status, result) in enumerate(results, 1):
        status_icon = "✅" if status == "SUCCESS" else "❌"
        print(f"{i}. '{test_string}': {status_icon} {status}")
        if status == "SUCCESS":
            print(f"   Result: '{result}'")
        else:
            print(f"   Error: {result[:100]}...")

    print(f"\n{'='*80}")

if __name__ == "__main__":
    test_gister_manually()