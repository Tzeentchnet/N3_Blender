def register() -> None:
    from .n3_blender.registration import register as register_addon

    register_addon()


def unregister() -> None:
    from .n3_blender.registration import unregister as unregister_addon

    unregister_addon()
