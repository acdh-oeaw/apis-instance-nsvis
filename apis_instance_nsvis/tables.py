from datetime import date

import django_tables2 as tables
from django.utils.translation import gettext_lazy as _

from apis_core.generic.tables import GenericTable
from apis_core.relations.tables import RelationsListTable


class AnnotationTable(GenericTable):
    issue = tables.TemplateColumn(
        template_code="<a href={{ record.get_absolute_url }}>{{ record.magazine_page.issue }}</a>"
    )
    labelstudio = tables.TemplateColumn(
        template_name="columns/labelstudio_link.html", exclude_from_export=True
    )
    topic = tables.TemplateColumn(template_code="{{ record.topic|join:', ' }}")
    depicted = tables.TemplateColumn(template_code="{{ record.depicted|join:', ' }}")
    clip = tables.TemplateColumn(
        template_code="<img class='thumbnail' src='{{ record.clip }}' loading='lazy' onerror='imgError(this);'>",
        exclude_from_export=True,
    )
    author = tables.TemplateColumn(template_name="columns/annotation_author.html")
    photographers = tables.TemplateColumn(
        template_name="columns/annotation_photographers.html"
    )
    ranking = tables.TemplateColumn(
        template_code='<abbr title="{{ record.ranking }}">{{ record.ranking|floatformat:-3 }}</abbr>'
    )
    caption = tables.Column(attrs={"td": {"class": "col-1"}})

    class Meta(GenericTable.Meta):
        exclude = ["desc", "id"]
        attrs = {"class": "table table-sm", "style": "font-size: 14px"}


class DatesColumn(tables.TemplateColumn):
    template_name = "apis_instance_nsvis/columns/dates.html"

    def __init__(self, *args, **kwargs):
        super().__init__(template_name=self.template_name, *args, **kwargs)


class TimespanTable(RelationsListTable):
    dates = DatesColumn()

    class Meta(RelationsListTable.Meta):
        sequence = (
            list(RelationsListTable.Meta.sequence)[:-3]
            + ["dates"]
            + list(RelationsListTable.Meta.sequence)[-3:]
        )

    def sort(self):
        def sort_date(val):
            d1 = getattr(val, "date_date_sort", None)
            d2 = getattr(val, "from_date_date_sort", None)
            d3 = getattr(val, "to_date_date_sort", None)
            return d1 or d2 or d3 or date.today()

        self.rows.data = sorted(self.rows.data, key=sort_date)

    def __init__(self, *args, **kwargs):
        kwargs["orderable"] = False
        kwargs["show_header"] = False
        if "/update/" not in kwargs["request"].path:
            self._meta.exclude = RelationsListTable.Meta.exclude + ("actions",)
        else:
            self._meta.exclude = RelationsListTable.Meta.exclude
        super().__init__(*args, **kwargs)
        self.sort()

    def paginate(self, *args, **kwargs):
        self.sort()
        super().paginate(*args, **kwargs)


class EntityInventoryRelationsTable(TimespanTable):
    extent = tables.Column()
    contact = tables.Column()

    class Meta(TimespanTable.Meta): ...


class EntityOrganizationRelationsTable(TimespanTable):
    details = tables.Column()

    class Meta(TimespanTable.Meta): ...


class EntityCareerRelationsTable(TimespanTable):
    details = tables.Column()

    #  class Meta(TimespanTable.Meta):
    #      sequence = (list(TimespanTable.Meta.sequence)[:-4] + ["details"] + list(TimespanTable.Meta.sequence)[-4:])
    class Meta(TimespanTable.Meta): ...


class EntityPlacesRelationsTable(TimespanTable):
    class Meta(TimespanTable.Meta): ...


class MagazineIssueTable(GenericTable):
    pages = tables.TemplateColumn(
        template_code="{{ record.magazinepage_set.count }}", orderable=False
    )
    annotations = tables.Column(empty_values=(), orderable=False)
    topics = tables.Column(empty_values=(), orderable=False)
    depicted = tables.Column(empty_values=(), orderable=False)

    def render_annotations(self, record):
        count = 0
        for page in record.magazinepage_set.all():
            count += page.annotation_set.count()
        return count

    def render_topics(self, record):
        topics = set()
        for page in record.magazinepage_set.all():
            for annotation in page.annotation_set.all():
                topics |= set(annotation.topic)
        return ", ".join(topics)

    def render_depicted(self, record):
        depicted = set()
        for page in record.magazinepage_set.all():
            for annotation in page.annotation_set.all():
                depicted |= set(annotation.depicted)
        return ", ".join(depicted)


class LiteratureTable(GenericTable):
    persons = tables.TemplateColumn(template_code="{{ record.person_set.count }}", orderable=False, verbose_name=_("persons"))


class ResearchSourcesTable(GenericTable):
    persons = tables.TemplateColumn(template_code="{{ record.person_set.count }}", orderable=False, verbose_name=_("persons"))
