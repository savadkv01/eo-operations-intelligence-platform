from feast import Entity
from feast.value_type import ValueType

aoi = Entity(
    name="aoi",
    value_type=ValueType.STRING,
    join_keys=["aoi_key"],
    description="Area-of-interest key used by Earth-observation products.",
)
scene = Entity(
    name="scene",
    value_type=ValueType.STRING,
    join_keys=["scene_key"],
    description="Searchable image-scene metadata record, not image pixels.",
)
vessel = Entity(
    name="vessel",
    value_type=ValueType.STRING,
    join_keys=["vessel_key"],
    description="Vessel identity; activity remains blocked pending event-grain evidence.",
)

ENTITIES = [aoi, scene, vessel]
