# app/ratelimit.py — limite de débit par adresse IP pour les routes publiques /v1.
#
# Seau à jetons en mémoire : suffisant tant que le service tourne sur une seule
# instance Railway. Avec plusieurs instances, il faudra passer par Redis.
import math
import time
from typing import Dict, Tuple

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse


def client_ip(request: Request) -> str:
    """Railway place l'adresse du visiteur en tête de X-Forwarded-For."""
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "inconnue"


class RateLimitMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, per_minute: int = 60, burst: int = 20, prefix: str = "/v1/",
                 exempt: str = "/v1/admin/") -> None:
        super().__init__(app)
        self.rate = per_minute / 60.0          # jetons rendus par seconde
        self.capacity = float(per_minute + burst)
        self.prefix = prefix
        self.exempt = exempt
        self.buckets: Dict[str, Tuple[float, float]] = {}   # ip → (jetons, horodatage)

    def _take(self, ip: str, now: float) -> float:
        """Retire un jeton ; renvoie 0 si accepté, sinon le délai d'attente en secondes."""
        tokens, last = self.buckets.get(ip, (self.capacity, now))
        tokens = min(self.capacity, tokens + (now - last) * self.rate)
        if tokens < 1:
            self.buckets[ip] = (tokens, now)
            return (1 - tokens) / self.rate
        self.buckets[ip] = (tokens - 1, now)
        if len(self.buckets) > 50_000:          # ménage : oublie les seaux pleins
            full = [k for k, (t, ts) in self.buckets.items() if t + (now - ts) * self.rate >= self.capacity]
            for k in full:
                del self.buckets[k]
        return 0.0

    async def dispatch(self, request: Request, call_next):
        if (self.rate <= 0 or request.method == "OPTIONS" or not request.url.path.startswith(self.prefix)
                or request.url.path.startswith(self.exempt)):
            return await call_next(request)
        wait = self._take(client_ip(request), time.monotonic())
        if wait:
            return JSONResponse(
                {"detail": "Trop de requêtes. Réessayez dans quelques secondes."},
                status_code=429,
                headers={"Retry-After": str(max(1, math.ceil(wait)))},
            )
        return await call_next(request)
