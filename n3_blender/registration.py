from __future__ import annotations

import bpy
from bpy.props import (
    BoolProperty,
    EnumProperty,
    FloatProperty,
    IntProperty,
    StringProperty,
)
from bpy_extras.io_utils import ImportHelper

from .attachment_preview import load_attachment_pair, parse_attachment_selection
from .blender_attachment import import_detached_attachment
from .blender_camera import import_camera_package
from .blender_character import import_character_package
from .blender_import import import_bm
from .blender_level import import_level_package
from .blender_navigation import (
    NAVIGATION_VERTICAL_OFFSET,
    import_navigation_package,
)
from .blender_resource import import_static_resource_package
from .blender_skin import import_skin
from .blender_terrain import import_bsmap_terrain_package
from .errors import N3FormatError


class N3_OT_import_bm(bpy.types.Operator, ImportHelper):
    bl_idname = "import_scene.n3_bm"
    bl_label = "Import N3 Model"
    bl_description = "Import loose N3 .bm model geometry and textures"
    bl_options = {"REGISTER", "UNDO"}

    filename_ext = ".bm"
    filter_glob: StringProperty(
        default="*.bm",
        options={"HIDDEN"},
    )
    scale: FloatProperty(
        name="Scale",
        description="Convert N3 coordinate units to Blender units",
        default=0.01,
        min=0.000001,
        soft_max=1.0,
    )
    load_textures: BoolProperty(
        name="Load Loose Textures",
        description="Decode matching .36t textures beside the model",
        default=True,
    )

    def execute(self, context: bpy.types.Context) -> set[str]:
        try:
            result = import_bm(
                context,
                self.filepath,
                scale=self.scale,
                load_textures=self.load_textures,
            )
        except (N3FormatError, OSError, ValueError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}

        for warning in result.warnings:
            print(f"N3 Asset Tools: {warning}")
        if result.warnings:
            self.report(
                {"WARNING"},
                f"Imported {len(result.objects)} meshes with "
                f"{len(result.warnings)} texture or shading warnings; "
                "see the console",
            )
        else:
            self.report(
                {"INFO"}, f"Imported {len(result.objects)} N3 meshes"
            )
        return {"FINISHED"}


class N3_OT_import_skin(bpy.types.Operator, ImportHelper):
    bl_idname = "import_scene.n3_skin"
    bl_label = "Import N3 Descriptor"
    bl_description = (
        "Import the model referenced by a loose N3 .skin descriptor"
    )
    bl_options = {"REGISTER", "UNDO"}

    filename_ext = ".skin"
    filter_glob: StringProperty(
        default="*.skin",
        options={"HIDDEN"},
    )
    scale: FloatProperty(
        name="Scale",
        description="Convert N3 coordinate units to Blender units",
        default=0.01,
        min=0.000001,
        soft_max=1.0,
    )
    load_textures: BoolProperty(
        name="Load Loose Textures",
        description="Decode matching .36t textures beside the model",
        default=True,
    )

    def execute(self, context: bpy.types.Context) -> set[str]:
        try:
            result = import_skin(
                context,
                self.filepath,
                scale=self.scale,
                load_textures=self.load_textures,
            )
        except (N3FormatError, OSError, ValueError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}

        for warning in result.warnings:
            print(f"N3 Asset Tools: {warning}")
        if result.warnings:
            self.report(
                {"WARNING"},
                f"Imported {len(result.objects)} meshes with "
                f"{len(result.warnings)} dependency or shading warnings; "
                "see the console",
            )
        else:
            self.report(
                {"INFO"},
                f"Imported {len(result.objects)} N3 descriptor meshes",
            )
        return {"FINISHED"}


class N3_OT_import_character_package(bpy.types.Operator, ImportHelper):
    bl_idname = "import_scene.n3_character_package"
    bl_label = "Import N3 Character Package"
    bl_description = (
        "Import a rigged N3 character from paired *_char_res.pak and "
        "*_char_tex.pak containers"
    )
    bl_options = {"REGISTER", "UNDO"}

    filename_ext = ".pak"
    filter_glob: StringProperty(
        default="*.pak",
        options={"HIDDEN"},
    )
    scale: FloatProperty(
        name="Scale",
        description="Convert N3 coordinate units to Blender units",
        default=0.01,
        min=0.000001,
        soft_max=1.0,
    )
    candidate_name: StringProperty(
        name="Candidate",
        description=(
            "Optional exact character descriptor name; empty selects the "
            "first fully recoverable candidate deterministically"
        ),
        default="",
    )
    animation_mode: EnumProperty(
        name="Animations",
        description=(
            "Choose which source clips become Blender Actions; source clip "
            "names, timing, and event semantics remain unverified"
        ),
        items=(
            ("NONE", "None", "Import the rig without Actions"),
            (
                "REPRESENTATIVE",
                "Representative",
                "Create metric-selected idle, locomotion, and action "
                "candidate Actions",
            ),
            (
                "SELECTED",
                "Selected Indices",
                "Create Actions for the indices and inclusive ranges in "
                "Clip Selection",
            ),
            (
                "ALL",
                "All Source Clips",
                "Create one neutrally named Action for every source clip",
            ),
        ),
        default="REPRESENTATIVE",
    )
    clip_selection: StringProperty(
        name="Clip Selection",
        description=(
            "Zero-based clip indices and inclusive ranges for Selected "
            "Indices mode, for example 0,2-5"
        ),
        default="",
    )

    def execute(self, context: bpy.types.Context) -> set[str]:
        try:
            result = import_character_package(
                context,
                self.filepath,
                candidate_name=self.candidate_name or None,
                scale=self.scale,
                animation_mode=self.animation_mode,
                clip_selection=(
                    self.clip_selection
                    if self.animation_mode == "SELECTED"
                    else ""
                ),
            )
        except (N3FormatError, OSError, ValueError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}

        for warning in result.warnings:
            print(f"N3 Asset Tools: {warning}")
        summary = (
            f"Imported {len(result.meshes)} meshes, "
            f"{len(result.armature.data.bones)} bones, and "
            f"{len(result.actions)} Actions"
        )
        if result.warnings:
            self.report(
                {"WARNING"},
                f"{summary} with {len(result.warnings)} warnings; "
                "see the console",
            )
        else:
            self.report({"INFO"}, summary)
        return {"FINISHED"}


class N3_OT_import_static_resource_package(
    bpy.types.Operator,
    ImportHelper,
):
    bl_idname = "import_scene.n3_static_resource_package"
    bl_label = "Import N3 Static Resource Package"
    bl_description = (
        "Import verified static model, descriptor, and texture pairs from "
        "paired *_res.pak and *_tex.pak containers without applying "
        "unproven map placement data"
    )
    bl_options = {"REGISTER", "UNDO"}

    filename_ext = ".pak"
    filter_glob: StringProperty(
        default="*.pak",
        options={"HIDDEN"},
    )
    scale: FloatProperty(
        name="Scale",
        description="Convert N3 coordinate units to Blender units",
        default=0.01,
        min=0.000001,
        soft_max=1.0,
    )

    def execute(self, context: bpy.types.Context) -> set[str]:
        try:
            result = import_static_resource_package(
                context,
                self.filepath,
                scale=self.scale,
            )
        except (N3FormatError, OSError, ValueError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}

        for warning in result.warnings:
            print(f"N3 Asset Tools: {warning}")
        summary = (
            f"Imported {len(result.asset_collections)} static assets as "
            f"{len(result.objects)} meshes"
        )
        if result.warnings:
            self.report(
                {"WARNING"},
                f"{summary} with {len(result.warnings)} warnings; "
                "see the console",
            )
        else:
            self.report({"INFO"}, summary)
        return {"FINISHED"}


class N3_OT_import_detached_attachment(bpy.types.Operator, ImportHelper):
    bl_idname = "import_scene.n3_detached_attachment"
    bl_label = "Import N3 Detached Attachment Preview"
    bl_description = (
        "Preview one explicitly inventoried descriptor occurrence as an "
        "unparented collection instance; no socket or local transform is inferred"
    )
    bl_options = {"REGISTER", "UNDO"}

    filename_ext = ".pak"
    filter_glob: StringProperty(default="*.pak", options={"HIDDEN"})
    texture_filepath: StringProperty(
        name="Texture Package",
        description="Explicitly selected texture package; no sibling is discovered",
        subtype="FILE_PATH",
    )
    resource_logical_path: StringProperty(
        name="Resource Logical Path",
        description="Relative resource archive identity used by the occurrence inventory",
    )
    texture_logical_path: StringProperty(
        name="Texture Logical Path",
        description="Relative texture archive identity used by the occurrence inventory",
    )
    resource_occurrence: IntProperty(
        name="Resource Archive Occurrence",
        description="Zero-based resource archive occurrence from the selected inventory",
        default=-1,
        min=-1,
    )
    texture_occurrence: IntProperty(
        name="Texture Archive Occurrence",
        description="Zero-based texture archive occurrence from the selected inventory",
        default=-1,
        min=-1,
    )
    selection_json: StringProperty(
        name="Occurrence Selection JSON",
        description=(
            "Explicit resource_archive, texture_archive and descriptor locators "
            "from the occurrence inventory, including member index, size and hashes"
        ),
    )
    allow_partial_untextured: BoolProperty(
        name="Allow Partial Untextured Diagnostic",
        description=(
            "Permit an entirely untextured detached preview when a texture "
            "reference is missing or ambiguous"
        ),
        default=False,
    )
    scale: FloatProperty(
        name="Preview Scale",
        description="Unverified N3-to-Blender scale hypothesis",
        default=0.01,
        min=0.000001,
        soft_max=1.0,
    )

    def execute(self, context: bpy.types.Context) -> set[str]:
        try:
            selection = parse_attachment_selection(self.selection_json)
            pair = load_attachment_pair(
                self.filepath,
                self.texture_filepath,
                resource_logical_path=self.resource_logical_path,
                texture_logical_path=self.texture_logical_path,
                resource_occurrence=self.resource_occurrence,
                texture_occurrence=self.texture_occurrence,
            )
            result = import_detached_attachment(
                context,
                pair,
                selection,
                scale=self.scale,
                allow_partial_untextured=self.allow_partial_untextured,
            )
        except (N3FormatError, OSError, ValueError, TypeError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}

        for warning in result.warnings:
            print(f"N3 Asset Tools: {warning}")
        if result.warnings:
            self.report(
                {"WARNING"},
                f"Imported detached diagnostic with {len(result.warnings)} "
                "warnings; see the console",
            )
        else:
            self.report({"INFO"}, "Imported detached diagnostic; socket remains unknown")
        return {"FINISHED"}


class N3_OT_import_bsmap_terrain_package(
    bpy.types.Operator,
    ImportHelper,
):
    bl_idname = "import_scene.n3_bsmap_terrain_package"
    bl_label = "Import N3 Terrain Package"
    bl_description = (
        "Import the BSMAP height grid, terrain material preview, and "
        "lossless auxiliary-grid diagnostics from a resource package"
    )
    bl_options = {"REGISTER", "UNDO"}

    filename_ext = ".pak"
    filter_glob: StringProperty(
        default="*.pak",
        options={"HIDDEN"},
    )
    scale: FloatProperty(
        name="Scale",
        description="Convert N3 coordinate units to Blender units",
        default=0.01,
        min=0.000001,
        soft_max=1.0,
    )
    apply_vertex_colors: BoolProperty(
        name="Apply Section 2 Vertex Colors",
        description=(
            "Multiply the terrain material by section 2 low RGB values; "
            "the color or lighting semantics are not engine-verified"
        ),
        default=False,
    )

    def execute(self, context: bpy.types.Context) -> set[str]:
        try:
            result = import_bsmap_terrain_package(
                context,
                self.filepath,
                scale=self.scale,
                apply_vertex_colors=self.apply_vertex_colors,
            )
        except (N3FormatError, OSError, ValueError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}

        for warning in result.warnings:
            print(f"N3 Asset Tools: {warning}")
        summary = (
            f"Imported {len(result.object.data.vertices)} terrain vertices "
            f"and {result.face_count} quad cells"
        )
        if result.warnings:
            self.report(
                {"WARNING"},
                f"{summary} with {len(result.warnings)} evidence "
                "limitations; see the console",
            )
        else:
            self.report({"INFO"}, summary)
        return {"FINISHED"}


class N3_OT_import_level_package(
    bpy.types.Operator,
    ImportHelper,
):
    bl_idname = "import_scene.n3_level_package"
    bl_label = "Import N3 Level Package"
    bl_description = (
        "Import textured BSMAP terrain and section-5 static prop "
        "placements, navigation, terrain grids, and unassigned prop-"
        "attribute diagnostics from paired level resource packages"
    )
    bl_options = {"REGISTER", "UNDO"}

    filename_ext = ".pak"
    filter_glob: StringProperty(
        default="*.pak",
        options={"HIDDEN"},
    )
    scale: FloatProperty(
        name="Scale",
        description="Convert N3 coordinate units to Blender units",
        default=0.01,
        min=0.000001,
        soft_max=1.0,
    )
    apply_inferred_transforms: BoolProperty(
        name="Apply Inferred Yaw and Scale",
        description=(
            "Preview packed yaw as byte/256 turns and nonzero scale "
            "components as byte/50; source bytes remain metadata"
        ),
        default=True,
    )
    apply_vertex_colors: BoolProperty(
        name="Apply Section 2 Vertex Colors",
        description=(
            "Multiply the terrain material by section 2 low RGB values; "
            "the color or lighting semantics are not engine-verified"
        ),
        default=False,
    )

    def execute(self, context: bpy.types.Context) -> set[str]:
        try:
            result = import_level_package(
                context,
                self.filepath,
                scale=self.scale,
                apply_inferred_transforms=(
                    self.apply_inferred_transforms
                ),
                apply_vertex_colors=self.apply_vertex_colors,
            )
        except (N3FormatError, OSError, ValueError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}

        for warning in result.warnings:
            print(f"N3 Asset Tools: {warning}")
        summary = (
            f"Imported {len(result.terrain.object.data.vertices)} terrain "
            f"vertices, {len(result.instances)} prop instances, and "
            f"{len(result.markers)} unsupported prop markers"
        )
        if result.warnings:
            self.report(
                {"WARNING"},
                f"{summary} with {len(result.warnings)} evidence or "
                "dependency warnings; see the console",
            )
        else:
            self.report({"INFO"}, summary)
        return {"FINISHED"}


class N3_OT_import_navigation_package(
    bpy.types.Operator,
    ImportHelper,
):
    bl_idname = "import_scene.n3_navigation_package"
    bl_label = "Import N3 Navigation Package"
    bl_description = (
        "Import the validated NAV triangle mesh and reciprocal adjacency "
        "from a level resource package"
    )
    bl_options = {"REGISTER", "UNDO"}

    filename_ext = ".pak"
    filter_glob: StringProperty(
        default="*.pak",
        options={"HIDDEN"},
    )
    scale: FloatProperty(
        name="Scale",
        description="Convert N3 coordinate units to Blender units",
        default=0.01,
        min=0.000001,
        soft_max=1.0,
    )
    vertical_offset: FloatProperty(
        name="Preview Vertical Offset",
        description=(
            "Raise the viewport wire overlay in Blender units to avoid "
            "terrain z-fighting without changing source vertices"
        ),
        default=NAVIGATION_VERTICAL_OFFSET,
        min=0.0,
        soft_max=1.0,
    )

    def execute(self, context: bpy.types.Context) -> set[str]:
        try:
            result = import_navigation_package(
                context,
                self.filepath,
                scale=self.scale,
                vertical_offset=self.vertical_offset,
            )
        except (N3FormatError, OSError, ValueError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}

        for warning in result.warnings:
            print(f"N3 Asset Tools: {warning}")
        self.report(
            {"WARNING"},
            f"Imported {len(result.mesh.polygons)} navigation faces and "
            f"{len(result.mesh.vertices)} unique vertices with "
            f"{len(result.warnings)} evidence limitations; see the console",
        )
        return {"FINISHED"}


class N3_OT_import_camera_package(
    bpy.types.Operator,
    ImportHelper,
):
    bl_idname = "import_scene.n3_camera_package"
    bl_label = "Import N3 Camera Package"
    bl_description = (
        "Import bounded static eye, target, and FOV preview states from "
        "CAM members in a level resource package"
    )
    bl_options = {"REGISTER", "UNDO"}

    filename_ext = ".pak"
    filter_glob: StringProperty(
        default="*.pak",
        options={"HIDDEN"},
    )
    scale: FloatProperty(
        name="Scale",
        description="Convert N3 coordinate units to Blender units",
        default=0.01,
        min=0.000001,
        soft_max=1.0,
    )
    include_shared: BoolProperty(
        name="Include Shared DEFAULT Cameras",
        description=(
            "Also import static state samples from DEFAULT CAM members; "
            "disabled by default to avoid duplicating generic cameras"
        ),
        default=False,
    )

    def execute(self, context: bpy.types.Context) -> set[str]:
        try:
            result = import_camera_package(
                context,
                self.filepath,
                scale=self.scale,
                include_shared=self.include_shared,
            )
        except (N3FormatError, OSError, ValueError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}

        for warning in result.warnings:
            print(f"N3 Asset Tools: {warning}")
        self.report(
            {"WARNING"},
            f"Imported {len(result.objects)} bounded camera-state "
            f"previews with {len(result.warnings)} evidence limitations; "
            "see the console",
        )
        return {"FINISHED"}


def _import_menu(
    self: bpy.types.Menu, _context: bpy.types.Context
) -> None:
    self.layout.operator(
        N3_OT_import_level_package.bl_idname,
        text="N3 Level Package (.pak)",
    )
    self.layout.operator(
        N3_OT_import_character_package.bl_idname,
        text="N3 Character Package (.pak)",
    )
    self.layout.operator(
        N3_OT_import_static_resource_package.bl_idname,
        text="N3 Static Resource Package (.pak)",
    )
    self.layout.operator(
        N3_OT_import_detached_attachment.bl_idname,
        text="N3 Detached Attachment Preview (.pak)",
    )
    self.layout.operator(
        N3_OT_import_bsmap_terrain_package.bl_idname,
        text="N3 Terrain Package (.pak)",
    )
    self.layout.operator(
        N3_OT_import_navigation_package.bl_idname,
        text="N3 Navigation Package (.pak)",
    )
    self.layout.operator(
        N3_OT_import_camera_package.bl_idname,
        text="N3 Camera Package (.pak)",
    )
    self.layout.operator(
        N3_OT_import_bm.bl_idname,
        text="N3 Model (.bm)",
    )
    self.layout.operator(
        N3_OT_import_skin.bl_idname,
        text="N3 Model Descriptor (.skin)",
    )


_CLASSES = (
    N3_OT_import_bm,
    N3_OT_import_skin,
    N3_OT_import_character_package,
    N3_OT_import_static_resource_package,
    N3_OT_import_bsmap_terrain_package,
    N3_OT_import_level_package,
    N3_OT_import_navigation_package,
    N3_OT_import_camera_package,
    N3_OT_import_detached_attachment,
)


def register() -> None:
    for cls in _CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.TOPBAR_MT_file_import.append(_import_menu)


def unregister() -> None:
    bpy.types.TOPBAR_MT_file_import.remove(_import_menu)
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
