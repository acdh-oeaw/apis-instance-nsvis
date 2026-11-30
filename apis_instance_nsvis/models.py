import json
import base64
import logging
from urllib.parse import urlparse, unquote
from pathlib import Path
from typing import Tuple
import httpx

from django.contrib.contenttypes.fields import GenericForeignKey, GenericRelation
from django.contrib.contenttypes.models import ContentType
from django.db import models
from django.utils.translation import gettext_lazy as _
from django.template.defaultfilters import slugify
from apis_core.entities.abc import E53_Place, E21_Person, E74_Group, SimpleLabelEntity
from apis_core.history.models import VersionMixin
from apis_core.apis_entities.models import AbstractEntity
from apis_core.relations.models import Relation
from apis_core.generic.abc import GenericModel, SimpleLabelModel
from apis_core.entities.abc import Entity
from django.contrib.postgres.fields import ArrayField
from django_interval.fields import FuzzyDateParserField
from django_json_editor_field.fields import JSONEditorField
from apis_instance_nsvis.utils import MyImgProxy, customdateparser

from auditlog.registry import auditlog

logger = logging.getLogger(__name__)


class MagazineIssue(GenericModel):
    magazine = models.CharField()
    issue = models.CharField()
    date = models.DateField()

    def __str__(self):
        return f"{self.magazine} - {self.issue}"


class MagazinePage(GenericModel):
    origurl = models.URLField()
    path = models.CharField()
    issue = models.ForeignKey(MagazineIssue, on_delete=models.PROTECT)

    @property
    def page(self):
        path, page = self.path.split("/")
        if "-" in page:
            _, page = page.split("-")
        return int(page)

    @property
    def imgproxypath(self):
        return f"23503/new/{self.path}.jpg"

    def __str__(self):
        return f"{self.issue}, page {self.page}"


class NsvisMixin:
    pass


class MongoDbModel(models.Model):
    data = models.JSONField()
    filename = models.TextField(blank=False, max_length=32)
    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE, null=True)
    object_id = models.PositiveIntegerField(null=True)
    content_object = GenericForeignKey("content_type", "object_id")


class MongoDbDataMixin(models.Model):
    mongodbdata = GenericRelation(MongoDbModel)

    class Meta:
        abstract = True


class SpecialArea(VersionMixin, MongoDbDataMixin, SimpleLabelModel):
    class Meta(SimpleLabelModel.Meta):
        verbose_name = _("Special Area")
        verbose_name_plural = _("Special Areas")


class Person(AbstractEntity, VersionMixin, MongoDbDataMixin, E21_Person):
    _default_search_fields = ["forename", "surname"]

    class Meta(E21_Person.Meta):
        ...

    class GenderChoices(models.TextChoices):
        MALE = "male", _("male")
        FEMALE = "female", _("female")

    # we override inherited fields to either disable or adapt them
    gender = models.CharField(blank=True, choices=GenderChoices, default="", max_length=4096, verbose_name=_("Gender"))
    date_of_birth = None
    date_of_death = None

    # custom fields:
    citizenship = models.CharField(blank=True, default="", max_length=4096, verbose_name=_("Citizenship"))
    address_comment = models.TextField(blank=True, default="", verbose_name=_("Address Comment"))
    membership_comment = models.TextField(blank=True, default="", verbose_name=_("Membership comment"))
    special_areas = models.ManyToManyField(SpecialArea, blank=True, verbose_name=_("Special areas"))
    party_comment = models.TextField(blank=True, default="", verbose_name=_("Party comment"))
    exile_comment = models.TextField(blank=True, default="", verbose_name=_("Exile comment"))
    profession_comment = models.TextField(blank=True, default="", verbose_name=_("Profession comment"))
    schema = {
            "title": "Inheritance",
            "type": "array",
            "format": "table",
            "items": {
                "type": "object",
                "properties": {
                    "contact": {
                        "type": "string",
                        "options": {
                            "inputAttributes": {
                                "placeholder": "contact",
                            }
                        }
                    },
                    "extent": {
                        "type": "string",
                        "options": {
                            "inputAttributes": {
                                "placeholder": "extent",
                            }
                        }
                    },
                    "comment": {
                        "type": "string",
                        "options": {
                            "inputAttributes": {
                                "placeholder": "comment",
                            }
                        }
                    }
                }
            }
        }
    options = {
        "theme": "bootstrap5",
        "disable_collapse": True,
        "disable_edit_json": True,
        "disable_properties": True,
        "disable_array_reorder": True,
        "disable_array_delete_last_row": True,
        "disable_array_delete_all_rows": True,
        "prompt_before_delete": False,
    }
    inheritance = JSONEditorField(schema=schema, options=options, null=True, verbose_name=_("Inheritance"))
    sources_schema = {
            "title": "Sources",
            "type": "array",
            "format": "table",
            "items": {
                "type": "string",
            }
        }
    research_sources = JSONEditorField(schema=sources_schema, options=options, null=True, verbose_name=_("Research sources"), editable=False)
    other_sources = JSONEditorField(schema=sources_schema, options=options, null=True, verbose_name=_("Other sources"))
    literature = JSONEditorField(schema=sources_schema, options=options, null=True, verbose_name=_("Literature"), editable=False)
    research_sources_new = models.ManyToManyField("ResearchSources", null=True, blank=True, verbose_name=_("research sources"))
    literature_new = models.ManyToManyField("Literature", null=True, blank=True, verbose_name=_("literature"))

    class Choices(models.TextChoices):
        YES = "YES", _("Yes")
        NO = "NO", _("No")
        UNK = "UNK", _("Unknown")
    work_ban = models.CharField(max_length=8, choices=Choices, default=Choices.UNK, verbose_name=_("Work ban during NS"))
    work_ns = models.CharField(max_length=9, choices=Choices, default=Choices.UNK, verbose_name=_("Worked during NS"))
    propaganda_membership = models.CharField(max_length=9, choices=Choices, default=Choices.UNK, verbose_name=_("Member in a propaganda company"))


def import_custom_osm(uri):
    uri = unquote(uri)
    import_uri, b64_data = uri.split("&data=")
    data = json.loads(base64.b64decode(unquote(b64_data)))
    latitude = data["latitude"]
    longitude = data["longitude"]

    ret = {"label": [data["label"]], "latitude": [latitude], "longitude": [longitude], "relations": {}, "same_as": [import_uri]}

    with httpx.Client() as client:
        for zoom in [5, 8, 10, 12, 13]:
            uri = f"https://nominatim.openstreetmap.org/reverse?lat={latitude}&lon={longitude}&extratags=1&format=json&zoom={zoom}"
            response = client.get(uri).json()
            city = response.get("address", {}).get("city") or response.get("address", {}).get("village")
            if city and data["city"] in city:
                if wikidata_id := response.get("extratags", {}).get("wikidata"):
                    logging.debug("Found city %s with wikidata ID %s for instance %s", city, wikidata_id, data["label"])
                    city_uri = f"http://wikidata.org/entity/{wikidata_id}"
                    ret["relations"]["apis_instance_nsvis.locatedin"] = {"curies": [city_uri], "obj": "apis_instance_nsvis.place"}
                break
    return ret


class Place(E53_Place, AbstractEntity, VersionMixin, MongoDbDataMixin):
    import_definitions = E53_Place.import_definitions | {"https://nominatim.openstreetmap.org/*": lambda x: {}}

    @classmethod
    def get_data_and_normalized_uri(cls, uri: str) -> Tuple[dict, str]:
        if uri.startswith("https://nominatim.openstreetmap.org/lookup?osm_ids="):
            uri = unquote(uri)
            import_uri, _ = uri.split("&data=")
            data = import_custom_osm(uri)
            return data, import_uri
        return super().get_data_and_normalized_uri(uri)


class Institution(AbstractEntity, VersionMixin, MongoDbDataMixin, E74_Group):
    """ Zeitschriften, Verlage, Agenturen, Partei + Vorfeldorganisation """
    class Meta(E74_Group.Meta):
        verbose_name = _("Institution")
        verbose_name_plural = _("Institutions")

    details = models.TextField(null=True, blank=True, verbose_name=_("details"))


class EducationType(AbstractEntity, SimpleLabelEntity, VersionMixin, MongoDbDataMixin):
    class Meta(SimpleLabelEntity.Meta):
        verbose_name = _("Education Type")
        verbose_name_plural = _("Education Types")


class ProfessionType(AbstractEntity, SimpleLabelEntity, VersionMixin, MongoDbDataMixin):
    class Meta(SimpleLabelEntity.Meta):
        verbose_name = _("Profession Type")
        verbose_name_plural = _("Profession Types")


class Annotation(AbstractEntity, Entity, VersionMixin):
    data = models.JSONField(null=True, editable=False)
    image = models.TextField(max_length=512, editable=False) #deprecated, use magazine_page
    issue = models.TextField(max_length=256, editable=False) #deprecated, use magazine_page
    lst_task_id = models.IntegerField(editable=False)
    lst_annotation_id = models.IntegerField(editable=False)
    lst_result_id = models.TextField(max_length=128, editable=False)

    author = ArrayField(models.CharField(), null=True)
    caption = models.TextField(blank=True, null=True)
    title = models.TextField(blank=True, null=True)
    depicted = ArrayField(models.CharField(), null=True)
    location = models.TextField(blank=True, null=True)
    topic = ArrayField(models.CharField(), null=True)
    other = models.TextField(blank=True, null=True)
    internal_comment = models.TextField(blank=True, null=True)
    photographers = models.JSONField(null=True, editable=False)
    warreporter = models.BooleanField(default=False)
    ranking = models.FloatField(editable=False, null=True)

    magazine_page = models.ForeignKey(MagazinePage, null=True, on_delete=models.PROTECT, editable=False)

    class Meta:
        ordering = ["pk"]
        unique_together = (('lst_task_id', 'lst_annotation_id', "lst_result_id"),)
        verbose_name = _("annotation")
        verbose_name_plural = _("annotations")

    def __str__(self):
        if self.data is not None:
            if label := self.data.get("iiif_label"):
                return f"{self.issue} ({label}) [{self.lst_result_id}]"
        return self.issue or f"Annotation: {self.id}"

    def save(self, *args, **kwargs):
        if self.author:
            self.ranking = 1/len(self.author)
        super().save(*args, **kwargs)

    def local_image(self):
        myimgproxy = MyImgProxy()
        return myimgproxy.calc(self.magazine_page.imgproxypath)

    @property
    def clip(self):
        myimgproxy = MyImgProxy()
        x = self.data["x"] / 100
        y = self.data["y"] / 100
        width = self.data["width"] / 100
        height = self.data["height"] / 100
        return myimgproxy.crop(self.magazine_page.imgproxypath, width, height, x, y)


class ResearchSources(SimpleLabelModel, VersionMixin):
    class Meta(SimpleLabelModel.Meta):
        verbose_name = _("research source")
        verbose_name_plural = _("research sources")


class Literature(SimpleLabelModel, VersionMixin):
    class Meta(SimpleLabelModel.Meta):
        verbose_name = _("literature")
        verbose_name_plural = _("literatures")


auditlog.register(SpecialArea, serialize_data=True)
auditlog.register(Person, serialize_data=True)
auditlog.register(Place, serialize_data=True)
auditlog.register(Institution, serialize_data=True)
auditlog.register(EducationType, serialize_data=True)
auditlog.register(ProfessionType, serialize_data=True)
auditlog.register(Annotation, serialize_data=True)
auditlog.register(ResearchSources, serialize_data=True)
auditlog.register(Literature, serialize_data=True)


class TimespanMixin(models.Model):
    from_date = FuzzyDateParserField(blank=True, null=True, parser=customdateparser)
    to_date = FuzzyDateParserField(blank=True, null=True, parser=customdateparser)

    class Meta:
        abstract = True


class NsvisRelationMixin:
    class Meta:
        ordering = ["pk"]


class CollaboratesWith(NsvisRelationMixin, TimespanMixin, VersionMixin, Relation):
    subj_model = Person
    obj_model = Person

    details = models.TextField(null=True, blank=True, verbose_name=_("details"))

    @classmethod
    def name(self) -> str:
        return _("collaborates with")

    @classmethod
    def reverse_name(self) -> str:
        return _("collaborates with")


class IsMemberOf(NsvisRelationMixin, TimespanMixin, VersionMixin, Relation):
    subj_model = Person
    obj_model = Institution

    @classmethod
    def name(self) -> str:
        return _("is member of")

    @classmethod
    def reverse_name(self) -> str:
        return _("has as member")


class IsInventoriedIn(NsvisRelationMixin, VersionMixin, Relation):
    subj_model = Person
    obj_model = Institution
    contact = models.CharField(blank=True, default="", max_length=4096)
    extent = models.CharField(blank=True, default="", max_length=4096)

    @classmethod
    def name(self) -> str:
        return _("is inventoried in")

    @classmethod
    def reverse_name(self) -> str:
        return _("inventories")


class IsLearningAt(NsvisRelationMixin, TimespanMixin, VersionMixin, Relation):
    subj_model = Person
    obj_model = EducationType

    details = models.CharField(blank=True, default="", max_length=4096, verbose_name=_("Details"))

    @classmethod
    def name(self) -> str:
        return _("is learning at")

    @classmethod
    def reverse_name(self) -> str:
        return _("has as student")


class WorksAs(NsvisRelationMixin, TimespanMixin, VersionMixin, Relation):
    subj_model = Person
    obj_model = ProfessionType

    details = models.CharField(blank=True, default="", max_length=4096, verbose_name=_("Details"))

    @classmethod
    def name(self) -> str:
        return _("is working as")

    @classmethod
    def reverse_name(self) -> str:
        return _("practiced by")


class LivesIn(NsvisRelationMixin, TimespanMixin, VersionMixin, Relation):
    subj_model = Person
    obj_model = Place

    @classmethod
    def name(self) -> str:
        return _("lives in")

    @classmethod
    def reverse_name(self) -> str:
        return _("has habitant")


class HasStudioIn(NsvisRelationMixin, TimespanMixin, VersionMixin, Relation):
    subj_model = Person
    obj_model = Place

    @classmethod
    def name(self) -> str:
        return _("has studio in")

    @classmethod
    def reverse_name(self) -> str:
        return _("is address for studio of")


class LocatedIn(NsvisRelationMixin, VersionMixin, Relation):
    subj_model = Place
    obj_model = Place

    @classmethod
    def name(self) -> str:
        return _("located in")

    @classmethod
    def reverse_name(self) -> str:
        return _("is location of")


class BornIn(NsvisRelationMixin, VersionMixin, Relation):
    subj_model = Person
    obj_model = Place
    date = FuzzyDateParserField(blank=True, null=True, parser=customdateparser)

    @classmethod
    def name(self) -> str:
        return _("born in")

    @classmethod
    def reverse_name(self) -> str:
        return _("is birth place of")


class DiedIn(NsvisRelationMixin, VersionMixin, Relation):
    subj_model = Person
    obj_model = Place
    date = FuzzyDateParserField(blank=True, null=True, parser=customdateparser)

    @classmethod
    def name(self) -> str:
        return _("died in")

    @classmethod
    def reverse_name(self) -> str:
        return _("is place of death of")


class ExileIn(NsvisRelationMixin, TimespanMixin, VersionMixin, Relation):
    subj_model = Person
    obj_model = Place

    @classmethod
    def name(self) -> str:
        return _("was in exile in")

    @classmethod
    def reverse_name(self) -> str:
        return _("was place of exile for")


class ImprisonedIn(NsvisRelationMixin, TimespanMixin, VersionMixin, Relation):
    subj_model = Person
    obj_model = Place

    @classmethod
    def name(self) -> str:
        return _("is imprisoned in")

    @classmethod
    def reverse_name(self) -> str:
        return _("is place of imprisonment for")


class IsInheritanceIn(NsvisRelationMixin, VersionMixin, Relation):
    subj_model = Person
    obj_model = Institution

    @classmethod
    def name(self) -> str:
        return _("is inheritance in")

    @classmethod
    def reverse_name(self) -> str:
        return _("contains inheritance of")


class PersonFoundsInstitution(NsvisRelationMixin, VersionMixin, Relation):
    subj_model = Person
    obj_model = Institution

    date = FuzzyDateParserField(blank=True, null=True, parser=customdateparser)

    @classmethod
    def name(self) -> str:
        return _("founded")

    @classmethod
    def reverse_name(self) -> str:
        return _("was founded by")


class PersonEmployedAtInstitution(NsvisRelationMixin, TimespanMixin, VersionMixin, Relation):
    subj_model = Person
    obj_model = Institution

    details = models.TextField(null=True, blank=True, verbose_name=_("details"))

    @classmethod
    def name(self) -> str:
        return _("was employee at")

    @classmethod
    def reverse_name(self) -> str:
        return _("had as employee")


class InstitutionLocatedInPlace(NsvisRelationMixin, VersionMixin, Relation):
    subj_model = Institution
    obj_model = Place

    start = FuzzyDateParserField(blank=True, null=True, parser=customdateparser)
    end = FuzzyDateParserField(blank=True, null=True, parser=customdateparser)

    @classmethod
    def name(self) -> str:
        return _("is located in")

    @classmethod
    def reverse_name(self) -> str:
        return _("is location for")


auditlog.register(CollaboratesWith)
auditlog.register(IsMemberOf)
auditlog.register(IsInventoriedIn)
auditlog.register(IsLearningAt)
auditlog.register(WorksAs)
auditlog.register(LivesIn)
auditlog.register(HasStudioIn)
auditlog.register(LocatedIn)
auditlog.register(BornIn)
auditlog.register(DiedIn)
auditlog.register(ExileIn)
auditlog.register(ImprisonedIn)
auditlog.register(IsInheritanceIn)
auditlog.register(PersonFoundsInstitution)
auditlog.register(InstitutionLocatedInPlace)
