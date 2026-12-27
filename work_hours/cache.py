import json
from hashlib import sha256
from uuid import uuid4

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from rest_framework.renderers import JSONRenderer

from employees.selectors import is_manager_or_admin

VERSION_KEY = "work-hours:summary-version"


def invalidate_summary_cache():
    if getattr(settings, "WORK_HOURS_CACHE_ENABLED", True):
        transaction.on_commit(lambda: cache.delete(VERSION_KEY))


def cached_summary_response(request, action, build_response):
    if not getattr(settings, "WORK_HOURS_CACHE_ENABLED", True):
        return build_response()
    from rest_framework.response import Response

    version = cache.get_or_set(VERSION_KEY, uuid4().hex, timeout=None)
    employee = None if is_manager_or_admin(request.user) else getattr(request.user, "employee_profile", None)
    identity = (
        version, request.user.pk, getattr(request.user, "role", None),
        request.user.is_superuser, getattr(employee, "pk", None), action, request.build_absolute_uri(),
    )
    key = "work-hours:summary:" + sha256(repr(identity).encode()).hexdigest()
    data = cache.get(key)
    if data is None:
        response = build_response()
        data = JSONRenderer().render(response.data)
        cache.set(key, data, timeout=60)
        return response
    return Response(json.loads(data))
