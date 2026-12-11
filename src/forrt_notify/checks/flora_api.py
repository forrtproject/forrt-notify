from collections.abc import Callable, Collection
from typing import Any

import httpx

from forrt_notify.checks.flora_data import FloraPair, map_outcome, valid_url
from forrt_notify.doi import normalize_doi
from forrt_notify.http import TransientHTTPError, request_with_retry


class FloraApiUnavailable(Exception):
    pass


class FloraApiSource:
    def __init__(
        self,
        client: httpx.Client,
        *,
        api_url: str,
        batch_size: int,
        timeout: float,
        replications_only: bool = False,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        self._client = client
        self._url = f"{api_url.rstrip('/')}/original-lookup"
        self._batch_size = max(1, batch_size)
        self._timeout = timeout
        self._replications_only = replications_only
        self._sleep = sleep

    def lookup(self, dois: Collection[str]) -> dict[str, list[FloraPair]]:
        unique = sorted(set(dois))
        pairs: dict[str, list[FloraPair]] = {}
        for start in range(0, len(unique), self._batch_size):
            batch = unique[start : start + self._batch_size]
            for key, result in self._fetch(batch).items():
                found = self._pairs_for(key, result)
                if found:
                    pairs.setdefault(key, []).extend(found)
        return pairs

    def _fetch(self, batch: list[str]) -> dict[str, Any]:
        extra: dict[str, Any] = {} if self._sleep is None else {"sleep": self._sleep}
        try:
            response = request_with_retry(
                self._client,
                "GET",
                self._url,
                params={"dois": ",".join(batch)},
                timeout=self._timeout,
                **extra,
            )
            if not response.is_success:
                raise FloraApiUnavailable(f"FLoRA API returned HTTP {response.status_code}")
            body = response.json()
        except FloraApiUnavailable:
            raise
        except (TransientHTTPError, httpx.HTTPError, ValueError) as exc:
            raise FloraApiUnavailable(f"FLoRA API request failed: {exc}") from exc
        results = body.get("results") if isinstance(body, dict) else None
        if not isinstance(results, dict):
            raise FloraApiUnavailable("FLoRA API returned an unexpected body")
        return results

    def _pairs_for(self, key: str, result: Any) -> list[FloraPair]:
        doi_o = normalize_doi(key)
        record = result.get("record") if isinstance(result, dict) else None
        if doi_o is None or not isinstance(record, dict):
            return []
        kinds = ("replications",) if self._replications_only else ("replications", "reproductions")
        pairs: list[FloraPair] = []
        for kind in kinds:
            for item in record.get(kind) or []:
                if not isinstance(item, dict):
                    continue
                outcome = map_outcome(item.get("outcome"))
                if outcome is None:
                    continue
                if self._replications_only and item.get("type") != "replication":
                    continue
                pairs.append(
                    FloraPair(
                        doi_o=doi_o,
                        doi_r=normalize_doi(item.get("doi")),
                        apa_ref_o=result.get("apa_ref"),
                        apa_ref_r=item.get("apa_ref"),
                        title_r=item.get("title"),
                        outcome=outcome,
                        oa_url_r=valid_url(item.get("url")),
                        type=item.get("type"),
                    )
                )
        return pairs
