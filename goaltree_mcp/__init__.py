"""GoalTree MCP standalone development navigation engine."""
from pathlib import Path


def _version():
    root = Path(__file__).resolve().parent.parent
    # A source distribution has no .git but preserves its built identity.
    if (root / 'PKG-INFO').is_file() and (root / 'pyproject.toml').is_file():
        from email.parser import BytesHeaderParser
        return BytesHeaderParser().parsebytes((root / 'PKG-INFO').read_bytes())['Version']
    if not (root / 'pyproject.toml').is_file() or not (root / 'VERSION').is_file():
        from importlib.metadata import version
        return version('goaltree-mcp')
    stamp = (root / 'VERSION').read_text().strip()
    if (root / '.git').exists() and (root / 'project.toml').is_file():
        import tomllib
        from .revision import current_build
        goals = tomllib.loads((root / 'project.toml').read_text())['goals']
        build = current_build(root, goals)
        if build and stamp != build['branch_version']:
            return build['development_version']
    return stamp


__version__ = _version()
