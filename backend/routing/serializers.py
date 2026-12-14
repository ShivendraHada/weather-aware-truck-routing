from __future__ import annotations

from datetime import datetime, timezone

from rest_framework import serializers

from .planner import ALLOWED_INTERVALS
from .weather import forecast_window_ok

MAX_LOAD_LB = 200_000


class LocationSerializer(serializers.Serializer):
    lat = serializers.FloatField(min_value=-90, max_value=90)
    lon = serializers.FloatField(min_value=-180, max_value=180)
    label = serializers.CharField(required=False, allow_blank=True, max_length=300)


class TripRequestSerializer(serializers.Serializer):
    origin = LocationSerializer()
    destination = LocationSerializer()
    departure = serializers.DateTimeField()  # ISO 8601; naive values are read as UTC
    load_weight_lb = serializers.FloatField(min_value=0, max_value=MAX_LOAD_LB)
    interval_miles = serializers.ChoiceField(choices=ALLOWED_INTERVALS, default=25)
    include_breaks = serializers.BooleanField(default=False)  # add HOS rest breaks to ETAs
    use_gusts = serializers.BooleanField(default=False)  # rate wind by gusts instead of sustained speed

    def validate_departure(self, value: datetime) -> datetime:
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    def validate(self, attrs):
        message = forecast_window_ok(attrs["departure"], attrs["departure"])
        if message:
            raise serializers.ValidationError({"departure": message})
        return attrs

    # Convenience accessors for views.
    @property
    def origin_latlon(self):
        o = self.validated_data["origin"]
        return (o["lat"], o["lon"])

    @property
    def destination_latlon(self):
        d = self.validated_data["destination"]
        return (d["lat"], d["lon"])
