# conftest.py
#
# Workaround for a real limitation in genlayer-test 0.29.2's "direct" test
# runner: gltest.direct reloads the contract *module* fresh for each
# direct_deploy() call, but genlayer.gl.genvm_contracts keeps a process-wide
# global (__known_contract__) that is set the first time a Contract
# subclass is defined and is never cleared between reloads. On a real
# GenVM node this guard is correct (one fresh WASM instance per call, so
# the global never survives across calls), but when running multiple
# pytest tests in-process against the same contract file, the second and
# later direct_deploy() calls fail with:
#   TypeError: only one contract is allowed; first: `...` second: `...`
#
# This fixture resets that global before and after every test so each test
# gets a clean slate. It does not touch contract logic at all -- only
# test-harness state -- and is required regardless of network conditions.

import pytest


@pytest.fixture(autouse=True)
def _reset_known_contract_registry():
    try:
        import genlayer.gl.genvm_contracts as genvm_contracts

        genvm_contracts.__known_contract__ = None
    except ImportError:
        pass
    yield
    try:
        import genlayer.gl.genvm_contracts as genvm_contracts

        genvm_contracts.__known_contract__ = None
    except ImportError:
        pass
