"""Staff documentation drawn from the active Resource profile, without catalog queries."""

from typing import get_args

from pydantic import BaseModel

from app.auth import Actor
from app.resources import csv_format, csv_io
from app.resources.profile import CHOICES, MEDIATORS, PROFILE
from app.resources.schemas import PublicationState
from app.resources.validation import PUBLICATION_REQUIRED, VOCABULARY


class Attribute(BaseModel):
    name: str
    label: str
    section: str
    description: str
    data_type: str
    multiple: bool
    control: str
    population: str
    example: str
    guidance: str | None = None
    choices: list[str]
    csv_heading: str | None
    legacy_csv_heading: str | None
    csv_example: str | None
    required_to_publish: bool
    ogm_warning: bool


class DistributionType(BaseModel):
    distribution_type: str
    uri: str


class ResourceReference(BaseModel):
    attributes: list[Attribute]
    distribution_types: list[DistributionType]


def resource_reference(actor: Actor) -> ResourceReference:
    columns = set(csv_io.columns(actor))
    choices = {
        **CHOICES,
        "b1g_publication_state_s": list(get_args(PublicationState)),
        "b1g_dct_mediator_sm": MEDIATORS,
    }
    return ResourceReference(
        attributes=[
            Attribute(
                **field,
                choices=choices.get(name, []),
                csv_heading=field["label"] if field["label"] in columns else None,
                legacy_csv_heading=csv_format.LABELS[csv_format.field_name(name)]
                if field["label"] in columns
                else None,
                csv_example=field["example"] if field["label"] in columns else None,
                required_to_publish=name in PUBLICATION_REQUIRED,
                ogm_warning=field["ogm"] and name != "gbl_mdVersion_s",
            )
            for name, field in PROFILE.items()
        ],
        distribution_types=VOCABULARY,
    )
