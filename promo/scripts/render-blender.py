"""Render a short 3D pomegranate-seed hero loop with Blender (CPU).

Usage:
    blender -b --python scripts/render-blender.py -- \
        --out assets/blender --frames 90 --fps 30 \
        --width 960 --height 540 --samples 16

Builds a stylised cut pomegranate from primitives in the POM OS palette:
cream rind, ruby seed mosaic, small crown, slow turn and a breathing key light.
It is a replaceable placeholder for the final Baku/Blender hero shot.
"""
import argparse
import math
import os
import random
import sys

import bpy


def srgb_to_linear(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def hex_rgb(value):
    value = value.lstrip("#")
    return tuple(srgb_to_linear(int(value[i : i + 2], 16) / 255) for i in (0, 2, 4))


def parse_args():
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    p = argparse.ArgumentParser()
    p.add_argument("--out", default="assets/blender/hero")
    p.add_argument("--frames", type=int, default=90)
    p.add_argument("--fps", type=int, default=30)
    p.add_argument("--width", type=int, default=1920)
    p.add_argument("--height", type=int, default=1080)
    p.add_argument("--samples", type=int, default=64)
    return p.parse_args(argv)


def material(name, rgb, roughness=0.38, emission=0.12):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (*rgb, 1.0)
    bsdf.inputs["Roughness"].default_value = roughness
    if "Emission Color" in bsdf.inputs:
        bsdf.inputs["Emission Color"].default_value = (*rgb, 1.0)
        bsdf.inputs["Emission Strength"].default_value = emission
    return mat


def make_seed_mesh(name, mat):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=12, ring_count=8, radius=1.0)
    obj = bpy.context.object
    obj.name = name
    mesh = obj.data
    mesh.materials.clear()
    mesh.materials.append(mat)
    for poly in mesh.polygons:
        poly.use_smooth = True
    bpy.data.objects.remove(obj, do_unlink=True)
    return mesh


def build_pomegranate(scene, palette):
    parent = bpy.data.objects.new("Pomegranate", None)
    scene.collection.objects.link(parent)

    def link(obj):
        scene.collection.objects.link(obj)
        obj.parent = parent
        return obj

    # Cream rind disc.
    bpy.ops.mesh.primitive_cylinder_add(vertices=96, radius=1.28, depth=0.1)
    rind = bpy.context.object
    rind.name = "rind"
    rind.data.materials.append(palette["cream"])
    rind.parent = parent
    for poly in rind.data.polygons:
        poly.use_smooth = True

    # Ruby seed mosaic: golden-angle spiral of ellipsoids.
    seed_mats = [palette["ruby"], palette["ruby_bright"], palette["ruby_deep"]]
    seed_meshes = [make_seed_mesh(f"seed-mesh-{i}", m) for i, m in enumerate(seed_mats)]
    rng = random.Random(7)
    count = 84
    golden = math.pi * (3 - math.sqrt(5))
    for i in range(count):
        r = 1.05 * math.sqrt((i + 0.5) / count)
        theta = i * golden
        # Leave a narrow cream seam so seeds read as separate pieces.
        r *= 0.97
        length = 0.125 + 0.02 * math.sin(i * 2.3)
        width = 0.088 + 0.012 * rng.random()
        seed = bpy.data.objects.new(f"seed-{i}", seed_meshes[i % 3])
        link(seed)
        seed.location = (r * math.cos(theta), r * math.sin(theta), 0.085 + 0.01 * (i % 3))
        seed.scale = (width, length, 0.045)
        seed.rotation_euler = (0, 0, theta + math.pi / 2 + 0.35 * math.sin(i * 1.9))

    # Small crown at the top, like the brand mark.
    for i in range(5):
        bpy.ops.mesh.primitive_cone_add(vertices=4, radius1=0.13, depth=0.38)
        point = bpy.context.object
        point.name = f"crown-{i}"
        point.data.materials.append(seed_mats[(i + 1) % 3])
        point.parent = parent
        spread = (i - 2) * 0.145
        point.location = (spread, 1.24 + 0.07 * (2 - abs(i - 2)) / 2, 0.06)
        point.rotation_euler = (math.radians(90), 0, -spread * 0.65)
        point.scale = (0.85, 0.85, 1.0 - 0.12 * abs(i - 2))

    # Tiny highlight spheres on the rind rim for depth.
    for i in range(7):
        a = math.radians(200 + i * 20)
        dot = bpy.data.objects.new(f"rim-dot-{i}", seed_meshes[1])
        link(dot)
        dot.location = (1.15 * math.cos(a), 1.15 * math.sin(a), 0.08)
        dot.scale = (0.022, 0.022, 0.012)

    return parent


def main():
    args = parse_args()
    out = os.path.abspath(args.out)
    os.makedirs(out, exist_ok=True)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = args.samples
    # This distro Blender build has no OpenImageDenoise; raise samples instead.
    scene.cycles.use_denoising = False
    scene.render.resolution_x = args.width
    scene.render.resolution_y = args.height
    scene.render.resolution_percentage = 100
    scene.render.fps = args.fps
    scene.render.image_settings.file_format = "PNG"
    scene.render.film_transparent = False
    scene.view_settings.view_transform = "Standard"

    palette = {
        "cream": material("POM cream", hex_rgb("#fff1df"), roughness=0.55, emission=0.2),
        "ruby": material("POM ruby", hex_rgb("#c11740"), roughness=0.32, emission=0.18),
        "ruby_bright": material("POM ruby bright", hex_rgb("#e5315b"), roughness=0.3, emission=0.18),
        "ruby_deep": material("POM ruby deep", hex_rgb("#8c1033"), roughness=0.36, emission=0.12),
    }

    world = bpy.data.worlds.new("POM cream world")
    world.use_nodes = True
    bg = world.node_tree.nodes["Background"]
    bg.inputs["Color"].default_value = (*hex_rgb("#fff1df"), 1.0)
    bg.inputs["Strength"].default_value = 1.0
    scene.world = world

    parent = build_pomegranate(scene, palette)

    aspect = args.width / args.height
    cam_data = bpy.data.cameras.new("Camera")
    cam_data.type = "ORTHO"
    cam_data.ortho_scale = max(3.1, 3.35 * aspect)
    cam = bpy.data.objects.new("Camera", cam_data)
    cam.location = (0.0, 0.08, 4.0)
    scene.collection.objects.link(cam)
    scene.camera = cam

    key_data = bpy.data.lights.new("Key", "AREA")
    key_data.energy = 45
    key_data.size = 3.2
    key = bpy.data.objects.new("Key", key_data)
    key.location = (-1.6, 2.0, 2.6)
    scene.collection.objects.link(key)

    fill_data = bpy.data.lights.new("Fill", "AREA")
    fill_data.energy = 18
    fill_data.size = 3.0
    fill = bpy.data.objects.new("Fill", fill_data)
    fill.location = (1.8, -1.4, 2.2)
    scene.collection.objects.link(fill)

    parent.rotation_euler = (0, 0, 0)
    for frame in range(1, args.frames + 1):
        t = (frame - 1) / max(args.frames - 1, 1)
        parent.rotation_euler = (0, 0, math.radians(-5 + 10 * t))
        key_data.energy = 38 + 14 * math.sin(t * math.pi * 2)
        scene.frame_set(frame)
        scene.render.filepath = os.path.join(out, f"pom-{frame:04d}.png")
        bpy.ops.render.render(write_still=True)

    print(f"Rendered {args.frames} frames to {out}")


if __name__ == "__main__":
    main()
