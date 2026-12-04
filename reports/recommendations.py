import re


def deduplicated_recommendations(data):
    cleaning = data.get("cleaning_recommendations") or []
    eda = (data.get("eda") or {}).get("recommendations", [])
    candidates = [
        (item.get("category", "Data quality"), item.get("message", ""))
        for item in cleaning
    ] + [
        (item.get("category", "Exploration"), item.get("message", ""))
        for item in eda
    ]
    column_names = sorted(
        {
            str(item.get("name"))
            for item in (data.get("overview") or {}).get("columns", [])
            if isinstance(item, dict) and item.get("name")
        },
        key=len,
        reverse=True,
    )
    recommendations = []
    seen = set()
    for category, raw_message in candidates:
        message = str(raw_message).strip()
        normalized = re.sub(r"[\W_]+", " ", message.casefold()).strip()
        key = ("text", normalized)
        if "outlier" in normalized:
            for column in column_names:
                if re.search(
                    rf"(?<!\w){re.escape(column.casefold())}(?!\w)",
                    message.casefold(),
                ):
                    key = ("outlier-review", column.casefold())
                    break
        if normalized and key not in seen:
            seen.add(key)
            recommendations.append((category, message))
    return recommendations
