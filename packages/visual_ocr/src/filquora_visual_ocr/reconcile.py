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
                    if text and g.text and text.strip() not in g.text:
                        g.text = g.direction = None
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


def label_lines(groups: list[Group]) -> list[Group]:
    """Join adjacent horizontal label fragments as an explicit line hypothesis.

    Digits and financial symbols prevent joining. Every original observation stays
    in the hypothesis, and the adapter's raw line results remain unchanged.
    """
    from .policy import bounds

    result: list[Group] = []
    ordered = sorted(
        groups,
        key=lambda g: (round(bounds(g.members[0].polygon)[1] / 4), bounds(g.members[0].polygon)[0]),
    )
    for candidate in ordered:
        x, y, r, b = bounds(candidate.members[0].polygon)
        for previous in result:
            if (
                not previous.text
                or not candidate.text
                or previous.direction is None
                or candidate.direction is None
            ):
                continue
            if any(not (c.isalpha() or c.isspace()) for c in previous.text + candidate.text):
                continue
            if (
                abs((previous.direction + 180) % 360 - 180) > 3
                or abs((candidate.direction + 180) % 360 - 180) > 3
            ):
                continue
            px, py, pr, pb = bounds(tuple(p for member in previous.members for p in member.polygon))
            height = min(b - y, pb - py)
            typical = (pr - px) / max(1, len(previous.text))
            if (
                abs(y - py) <= height * 0.2
                and abs((b - y) - (pb - py)) <= height * 0.25
                and 0 <= x - pr <= typical * 1.5
            ):
                previous.members.extend(candidate.members)
                previous.text += " " + candidate.text
                break
        else:
            result.append(Group(list(candidate.members), candidate.text, candidate.direction))
    return result
