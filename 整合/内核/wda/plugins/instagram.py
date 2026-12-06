"""Instagram 图文轮播、Reels 的发布和拉数。"""

from __future__ import annotations

from ..overseas.transport import manual_media_publish, pull_json

_METRICS = "https://graph.facebook.com/v21.0/insights"


class InstagramPlugin:
    name = "instagram"

    def publish(self, pack: dict) -> dict:
        return manual_media_publish()

    def pull_metrics(self, external_id: str) -> dict:
        pulled = pull_json(self.name, _METRICS, external_id)
        if not pulled.get("ok"):
            return pulled
        raw = pulled["raw"]
        return {
            "ok": True,
            "views": raw.get("views") if raw.get("views") is not None else raw.get("impressions"),
            "completion_rate": raw.get("completion_rate"),
            "engagements": raw.get("engagements"),
            "engagement_parts": raw.get("engagement_parts") or {},
            "follower_delta": raw.get("follower_delta"),
        }
