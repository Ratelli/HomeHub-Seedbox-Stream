from homehub_web.filecore.services.media_protection import guard_nas_media_sources

from homehub_web.filecore.services.files import (
    validate_relative_path
)

from homehub_web.filecore.services.file_operations import (
    prepare_copy,
    validate_new_name
)


def prepare_move(
    source_paths,
    destination_path=""
):

    with guard_nas_media_sources(source_paths):

        result = prepare_copy(
            source_root="files",
            source_paths=source_paths,
            destination_root="files",
            destination_path=destination_path
        )

    return {
        **result,
        "operation": "move",
        "remove_source_after_verification": True
    }


def prepare_rename(
    source_path,
    new_name
):

    parts = validate_relative_path(
        source_path
    )

    if not parts:

        raise ValueError(
            "A raiz nao pode ser renomeada"
        )

    validate_new_name(new_name)

    if parts[-1].casefold() == new_name.casefold():

        raise ValueError(
            "O novo nome deve ser diferente do atual"
        )

    parent = "/".join(parts[:-1])

    with guard_nas_media_sources([source_path]):

        result = prepare_copy(
            source_root="files",
            source_paths=[source_path],
            destination_root="files",
            destination_path=parent,
            rename_to=new_name
        )

    return {
        **result,
        "operation": "rename",
        "old_name": parts[-1],
        "new_name": new_name,
        "remove_source_after_verification": True
    }


from homehub_web.filecore.services.copy_execution import execute_copy


def execute_move(
    source_paths,
    destination_path="",
    *,
    on_progress=None,
    is_cancelled=None
):

    result = execute_copy(
        "files",
        source_paths,
        "files",
        destination_path,
        relocate=True,
        on_progress=on_progress,
        is_cancelled=is_cancelled
    )

    return {
        **result,
        "operation": "move"
    }


def execute_rename(
    source_path,
    new_name,
    *,
    on_progress=None,
    is_cancelled=None
):

    parts = validate_relative_path(
        source_path
    )

    if not parts:

        raise ValueError(
            "A raiz nao pode ser renomeada"
        )

    validate_new_name(new_name)

    if parts[-1].casefold() == new_name.casefold():

        raise ValueError(
            "O novo nome deve ser diferente do atual"
        )

    parent = "/".join(parts[:-1])

    result = execute_copy(
        "files",
        [source_path],
        "files",
        parent,
        relocate=True,
        rename_to=new_name,
        on_progress=on_progress,
        is_cancelled=is_cancelled
    )

    return {
        **result,
        "operation": "rename"
    }
