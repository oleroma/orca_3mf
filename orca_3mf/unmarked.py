"""Objects that were found to have no support marks in a version, remembered from one build to the next.

Finding that out means setting the version's values in the scene and back, which takes Blender seconds, and a script
such as Grip's builds a dozen projects with the same part one after the other. Only without a window: there nobody
edits the scene between two builds. What a script changes in between shows in Blender's own list of changes, and
everything is forgotten then; so it is when a file is opened. (A script that gives marks to an object that is not
shown in the scene is not seen: it has to call forget.)
"""
import contextlib

import bpy

_known = set()
_own = []  # not empty while the build itself changes the scene


@bpy.app.handlers.persistent
def forget(*args):
    _known.clear()


def known(key):
    """Whether key was remembered and nothing changed since."""
    if not bpy.app.background or not _known:
        return False
    bpy.context.view_layer.update()  # changes made until now are listed (changed, below) only when Blender updates
    return key in _known


def remember(key):
    if bpy.app.background:
        _known.add(key)


@contextlib.contextmanager
def own_changes():
    """Changes made in here are put back by who makes them, so they count as none."""
    bpy.context.view_layer.update()  # the changes made before still count
    _own.append(True)
    try:
        yield
    finally:
        _own.pop()


@bpy.app.handlers.persistent
def changed(scene, depsgraph=None):
    if _known and not _own and (depsgraph is None or any(not isinstance(u.id, bpy.types.Scene)
                                                         for u in depsgraph.updates)):
        forget()


HANDLERS = (("depsgraph_update_post", changed), ("load_post", forget), ("undo_post", forget), ("redo_post", forget))


def register():
    unregister()
    for name, handler in HANDLERS:
        getattr(bpy.app.handlers, name).append(handler)


def unregister():
    for name, handler in HANDLERS:
        handlers = getattr(bpy.app.handlers, name)
        for old in list(handlers):
            if old.__module__ == __name__ and old.__name__ == handler.__name__:
                handlers.remove(old)
    forget()
