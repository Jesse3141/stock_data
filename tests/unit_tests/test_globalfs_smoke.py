"""Smoke test proving pytest is wired and the globalfs package imports."""


def test_globalfs_package_imports():
    import src.globalfs  # noqa: F401


def test_pytest_markers_registered(request):
    # 'live' marker must be declared in pytest.ini so -m "not live" works.
    markers = request.config.getini("markers")
    assert any(m.startswith("live") for m in markers)
