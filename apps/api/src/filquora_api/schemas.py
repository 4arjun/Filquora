from filquora_contracts.v1 import EXPORT_TYPES


def schemas() -> dict[str, object]:
    return {cls.__name__: cls.model_json_schema() for cls in EXPORT_TYPES}
