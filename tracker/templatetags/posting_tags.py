from django import template
from django.utils.safestring import mark_safe

from tracker.posting_body import render_markdown

register = template.Library()


@register.filter
def posting_html(markdown: str) -> str:
    return mark_safe(render_markdown(markdown or ""))
