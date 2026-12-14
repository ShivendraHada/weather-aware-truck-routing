from __future__ import annotations

import logging

from django.conf import settings
from django.http import FileResponse, HttpResponse
from rest_framework.decorators import api_view
from rest_framework.response import Response

from . import geocode, planner
from .osrm import NoRouteError, RoutingError
from .serializers import TripRequestSerializer
from .weather import RateLimitedError, WeatherError

logger = logging.getLogger(__name__)


def _error(message: str, status: int) -> Response:
    return Response({"error": message}, status=status)


@api_view(["GET"])
def health(request):
    return Response({"status": "ok"})


@api_view(["GET"])
def geocode_view(request):
    try:
        results = geocode.search(request.query_params.get("q", ""))
    except geocode.GeocodeError as exc:
        return _error(str(exc), 502)
    return Response({"results": results})


def _run(request, fn):
    ser = TripRequestSerializer(data=request.data)
    ser.is_valid(raise_exception=True)
    data = ser.validated_data
    try:
        return Response(fn(ser, data))
    except NoRouteError as exc:
        return _error(str(exc), 422)
    except RoutingError as exc:
        return _error(str(exc), 502)
    except RateLimitedError as exc:
        return _error(str(exc), 503)
    except WeatherError as exc:
        return _error(str(exc), 502)


@api_view(["POST"])
def plan_view(request):
    return _run(
        request,
        lambda ser, d: planner.plan_trip(
            ser.origin_latlon, ser.destination_latlon, d["departure"], d["load_weight_lb"], int(d["interval_miles"]),
            d["include_breaks"], d["use_gusts"],
        ),
    )


@api_view(["POST"])
def heatmap_view(request):
    return _run(
        request,
        lambda ser, d: planner.heatmap(ser.origin_latlon, ser.destination_latlon, d["departure"], d["load_weight_lb"],
            d["include_breaks"], d["use_gusts"],
        ),
    )


def spa_index(request):
    """Serve the built React app (client-side routing fallback)."""
    index = settings.FRONTEND_DIST / "index.html"
    if not index.exists():
        return HttpResponse(
            "Frontend build not found. Run `npm run build` in /frontend (or use the Vite dev server).",
            status=404,
            content_type="text/plain",
        )
    return FileResponse(open(index, "rb"), content_type="text/html")
