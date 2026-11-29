from dataclasses import dataclass

from filquora_contracts.visual import VisualLine

from .policy import area, iou


@dataclass
class Group:
    members: list[VisualLine]
    text: str | None
    direction: float | None


def group(lines: list[VisualLine]) -> list[Group]:
    """Collapse only spatial duplicates across tiles; keep conflicting evidence."""
    groups: list[Group] = []
    for line in sorted(lines, key=lambda observation: observation.clipped):
        reading = line.readings[line.preferred] if line.preferred is not None else None
        text = reading.text if reading else None
        angle = reading.direction if reading else None
        for g in groups:
            # A crop-edge fragment can be enclosed by a complete observation from
            # an overlapping crop. Preserve its raw reading as a fragment member.
            complete = next((member for member in g.members if not member.clipped), None)
            if line.clipped and complete and complete.region != line.region:
                overlap = iou(complete.polygon, line.polygon)
                fragment_area = abs(area(line.polygon))
                intersection = (
                    overlap * (abs(area(complete.polygon)) + fragment_area) / (1 + overlap)
                )
                if fragment_area > 0 and intersection / fragment_area >= 0.9:
                    g.members.append(line)
                    break
            if all(
                m.region != line.region and iou(m.polygon, line.polygon) >= 0.65 for m in g.members
            ):
                g.members.append(line)
                if g.text != text or (
                    angle is not None
                    and g.direction is not None
                    and abs((angle - g.direction + 180) % 360 - 180) > 12
                ):
                    g.text = g.direction = None
                break
        else:
            groups.append(Group([line], text, angle))
    return groups
