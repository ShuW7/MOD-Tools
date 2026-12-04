"""Resolve Windows AssetBundle filenames across the install and hot-update trees."""
import re

INSTALL = "Arknights_Data/StreamingAssets/AB/Windows"
HOT = "Arknights_Data/PersistentData/Bundles"
_HASH = re.compile(r"\.[0-9a-f]{6}(?=\.ab$)", re.I)


def logical_name(relative):
    return _HASH.sub("", relative).casefold()


def resolve_bundle(roots, relative):
    """Prefer an exact filename, then a unique version in the same directory, per root."""
    for root in roots:
        file = root / relative
        if file.is_file():
            return file.relative_to(root).as_posix(), file
        if not file.parent.is_dir():
            continue
        key = logical_name(file.name)
        matches = [item for item in file.parent.iterdir() if logical_name(item.name) == key and item.is_file()]
        if len(matches) > 1:
            raise ValueError("Ambiguous AssetBundle target: " + relative)
        if matches:
            return matches[0].relative_to(root).as_posix(), matches[0]
    return None
