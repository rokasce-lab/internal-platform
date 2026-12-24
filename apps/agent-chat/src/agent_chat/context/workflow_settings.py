"""A workflow's settings: exact values that a use case keeps in a file in its own folder, such as the score at which an
event is kept or a list of event types. Read through the platform rather than by the use case itself, so that they are
checked against a schema when the server starts, have a version, and are copied onto every run (docs/architecture.md,
"A workflow's settings").

A use case declares each file with `Settings` on its workflow. The run layer loads them when the workflow is registered
and gives a step the checked values (`context.settings[name]`). Only reading files is built. Reading from
business-context-service, once a team that doesn't use git must change its values, would change how `load` reads,
without a change to any use case.
"""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from pydantic import TypeAdapter, ValidationError


class SettingsError(ValueError):
    """A file that is missing or can't be read, or a value its schema refuses. The message names the file and the
    field."""


@dataclass(frozen=True)
class Settings:
    """One source of settings, as a use case declares it on its workflow."""

    name: str  # what a step finds them under, and what the run records
    file: Path  # YAML (or JSON), in the use case's folder
    schema: Any  # what pydantic can check against: a model, a dataclass, `list[...]`. A step gets what it makes

    def check(self, values: Any) -> Any:
        """The values as the file gives them, as the schema makes them."""
        try:
            return TypeAdapter(self.schema).validate_python(values)
        except ValidationError as error:
            raise SettingsError(f"{self.file}: {_problems(error)}") from None

    def check_copy(self, values: Any, where: str) -> Any:
        """Values as JSON holds them, as the schema makes them: a strict schema takes a date or a UUID from JSON only
        in the form JSON gives it. `where` says where they came from, for the error."""
        try:
            return TypeAdapter(self.schema).validate_json(json.dumps(values))
        except ValidationError as error:
            raise SettingsError(f"{where}: {_problems(error)}") from None

    def as_json(self, checked: Any) -> Any:
        """Checked values as JSON holds them, to be stored on a run and checked again from there."""
        return TypeAdapter(self.schema).dump_python(checked, mode="json")


@dataclass(frozen=True)
class Loaded:
    name: str
    version: str  # the file's content hash; where business-context-service's version id goes once read from there
    values: Any  # checked, and as JSON holds them

    def record(self) -> dict[str, Any]:
        """What a run keeps of it, in its `context`."""
        return {"name": self.name, "version": self.version, "values": self.values}


def load(settings: Settings) -> Loaded:
    """Read and checked, as the file gives them and as a run's copy will hold them: SettingsError says what is wrong,
    naming the file and the field."""
    version, values = _read(settings)
    stored = settings.as_json(settings.check(values))
    settings.check_copy(stored, f"{settings.file}, as a run keeps it")
    return Loaded(settings.name, version, stored)


def _read(settings: Settings) -> tuple[str, Any]:
    """The file's version and its values, not yet checked."""
    try:
        content = settings.file.read_bytes()
    except OSError as error:
        raise SettingsError(f"{settings.file}: {error.strerror or error}") from None
    try:
        values = yaml.safe_load(content)
    except yaml.YAMLError as error:
        raise SettingsError(f"{settings.file}: not YAML: {error}") from None
    return f"sha256:{hashlib.sha256(content).hexdigest()}", values


def _problems(error: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(part) for part in problem['loc']) or 'the whole file'}: {problem['msg']}"
        for problem in error.errors(include_url=False)
    )
