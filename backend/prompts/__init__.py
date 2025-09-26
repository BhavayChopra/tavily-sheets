"""Prompt templating utilities."""

from importlib import resources
from typing import Dict

from jinja2 import Environment, FileSystemLoader, select_autoescape


def _build_env() -> Environment:
    package_path = resources.files(__package__)
    loader = FileSystemLoader(str(package_path))
    return Environment(loader=loader, autoescape=select_autoescape(enabled_extensions=()))


_ENV = _build_env()


def render_template(template_name: str, context: Dict) -> str:
    template = _ENV.get_template(template_name)
    return template.render(**context)


