# The `.fxrec` effect recording

One visual effect, recorded particle by particle, in one file. The hub redraws it in 3D, so you can turn it, stop it and look at a single emitter. Nothing in the format belongs to one engine: Unreal's exporter is in [`exporters/unreal`](../exporters/unreal/record_niagara.py), and an exporter for Unity, Godot or your own engine only has to write what is described here.

Why a recording and not a video or a live view: a flipbook or video is fixed to the angles you rendered and grows with each one, and a live view needs the engine running. A recording holds the real particles, opens from any angle on any computer, and small effects take tens of kilobytes before the optional engine pictures.

## The file

A ZIP archive. Use *stored* or *deflate* entries only: no encryption, no ZIP64, no folders, no name twice, correct checksums.

| Entry | Holds |
|---|---|
| `effect.json` | the manifest below, UTF-8 |
| `particles.bin` | every particle value of every frame, little-endian |
| `*.png` | material textures and the engine pictures |
| `*.glb` | meshes used by mesh particles |

The hub refuses a file that breaks any rule on this page or passes these limits: 512 MB unpacked, 36,000 frames, 240 frames a second, 256 renderers, 256 materials, 1,000,000 particles (each renderer's fullest frame, added up), 2,000,000 mesh vertices, pictures of 8,192 pixels a side and 134 million pixels together. A phone or tablet opens files of up to 64 MB, unpacked as well.

**Space:** right-handed, Y up, metres, like glTF. Quaternions are `x, y, z, w`. Unreal (left-handed, Z up, centimetres) converts with `(x, y, z) → (x, z, y) / 100` and `(x, y, z, w) → (-x, -z, -y, w)`.

**Colour:** linear light, not clamped. 1.0 is a white surface; glow goes above it.

## The manifest

```json
{
  "format": "fxrec", "version": 1, "name": "NS_Spark",
  "fps": 60, "frames": 90, "loop": false, "poster_frame": 12,
  "bounds": [[-0.5, 0, -0.5], [0.5, 1.2, 0.5]],
  "source": {"engine": "Unreal Engine", "version": "5.9.0", "asset": "/Game/VFX/NS_Spark"},
  "data": "particles.bin",
  "emitters": [{"name": "Sparks", "renderers": [ ... ]}],
  "materials": [ ... ],
  "notes": [],
  "reference": { ... }
}
```

| Field | Meaning |
|---|---|
| `version` | `1`. A reader refuses a version it does not know. New optional fields and tracks do not change it. |
| `loop` | `true` when the effect was still running at the last frame. Information only. |
| `poster_frame` | the fullest frame, used for the thumbnail |
| `bounds` | corners of the space the particles fill, sprite sizes included |
| `tone` | leave out for the film curve engines use by default; `"none"` shows colours as plain sRGB |
| `notes` | what could not be recorded: `{"emitter": "Sparks", "renderer": "…", "note": "renderer_not_recorded"}` |

An emitter has one entry in `renderers` for each way its particles are drawn. Renderers are drawn in file order.

### Every renderer

| Field | Meaning |
|---|---|
| `type` | `sprite`, `mesh` or `ribbon`. Others are skipped. |
| `counts` | particles in each frame; as many numbers as `frames` |
| `constants` | values that never change: `{"rotation": [0.5]}` |
| `tracks` | values in the binary: `{"position": {"type": "f32", "size": 3, "offset": 0}}` |

A track holds all frames one after another, `size` numbers per particle, `sum(counts)` particles in all. `type` is `f32` or `f16` (half float). `offset` is in bytes; align it to 4. Frame *n* starts at particle `counts[0] + … + counts[n-1]`. Use `f32` for `position` and `f16` for the rest. `position` is always a track; any other value may be a constant, a track, or left out for its default.

### `sprite`

| Value | Size | Default | Meaning |
|---|---|---|---|
| `position` | 3 | required | centre |
| `color` | 4 | 1, 1, 1, 1 | multiplies the material |
| `size` | 2 | 1, 1 | full width and height in metres |
| `rotation` | 1 | 0 | radians, clockwise on screen |
| `pivot` | 2 | 0.5, 0.5 | the point of the sprite that sits on `position`, from the top left |
| `uv_scale` | 2 | 1, 1 | repeats the texture (without a flipbook `grid`) |
| `frame` | 1 | 0 | flipbook cell, counted along the rows |
| `camera_offset` | 1 | 0 | metres towards the camera |
| `facing` | 3 | | the direction to face, with `"facing": "custom"` |
| `alignment` | 3 | | the direction the sprite's up side points, with `"alignment": "custom"` |

Fields: `material` (index), `sort` (`true`: far to near), `facing` (`camera` = parallel to the screen, `camera_position` = towards the camera point, `custom`), `alignment` (`none`, `custom`), `grid` (`[columns, rows]` of the flipbook), `blend_frames` (fade between cells). Engines that align sprites to velocity write the velocity direction as `alignment`.

### `mesh`

`position` (3), `orientation` (4), `scale` (3), `color` (4). Fields: `mesh` (GLB entry), `materials` (one index per glTF material of the GLB), `facing` (`none`, `camera`, `camera_position`; the mesh's X axis turns to the camera). The GLB holds geometry only, at most 2,000,000 vertices, inside the file itself: no images, textures, `uri`, extensions, skins, animations or sparse accessors.

### `ribbon`

`position` (3), `color` (4), `size` (1, width in metres), `rotation` (1, twist), `ribbon` (1, which strip the particle belongs to), `facing` (3). Particles are stored strip by strip, in the order they are joined. Fields: `material`, `facing` (`camera`, `custom` = the surface faces `facing`, `side` = the width runs along `facing`), `uv`: `{"tile": 0, "spread": "length", "scale": [1, 1], "offset": [0, 0]}`. `tile` above 0 repeats the texture every so many metres; otherwise it is stretched once over the strip, by `length` or `even`ly per particle.

### Materials

```json
{"name": "M_Soft", "blend": "additive", "shading": "unlit", "two_sided": true,
 "particle_color": true, "particle_alpha": true, "texture": "material_0.png", "intensity": 1.0, "notes": []}
```

`blend` is `opaque`, `masked`, `translucent`, `additive` or `modulate`; `shading` is `unlit` or `lit`. `texture` is an sRGB PNG whose colour is **already multiplied by its opacity**, with the opacity in alpha; the colour is multiplied by `intensity`, so values above 1 fit. Without a texture, `color` gives `[r, g, b, a]`, multiplied the same way. `particle_color` and `particle_alpha` say whether the particle's colour and opacity reach the material. `modulate` multiplies what is behind it by its colour: exactly for other particles of the effect, by the colour's average for the stage behind the effect.

`notes` lists what the picture leaves out: `lit`, `time`, `dynamic_parameter`, `scene_color`, `scene_depth`, `flipbook_texture`, `blend_mode`, `no_color`, `empty_bake`. The viewer shows them in the emitter list.

### Engine pictures (optional)

```json
{"image": "reference.png", "cover": "reference_cover.png", "poster": "poster.png",
 "tile": 512, "columns": 8, "count": 17, "every": 1,
 "camera": {"position": [-0.47, 0.44, -0.47], "target": [0, 0.09, 0], "fov": 40}}
```

`image` is a sheet of square pictures over black, `tile` pixels wide, `columns` in a row, one for every `every`th frame. Frames past `count` have no picture. `cover` has the same layout; its alpha is how much background shows through (1 = all). `fov` is in degrees. The viewer puts its camera in the same place, so both pictures lie exactly on each other.

## Recording from Unreal

1. Get `exporters/unreal/record_niagara.py` from the [repository](https://github.com/SoftHamzzi/GameAssetHub) (it is not in the release ZIP).
2. In the open editor, choose **Python** in the console at the bottom and run:

```python
import sys; sys.path.insert(0, r'C:/GameAssetHub/exporters/unreal')
import record_niagara
record_niagara.record('/Game/VFX/NS_Spark', r'D:/Library/Fx', seconds=3, fps=60)
```

The first value can be one system, a content folder (its subfolders are kept), a list, or `{path: {'User.Color': [1, .6, .2, 1]}}` to set User parameters. `reference=False` leaves out the engine pictures and makes the file much smaller. The script needs the Niagara plugin and Python Editor Script Plugin, saves nothing in the project and removes its temporary actors. It was made and tested with Unreal Engine 5.9.

## What the redraw cannot match

The recorder takes one still picture of each material, then the particle data moves it. So these differ from the engine:

- Material graphs that do more than colour a texture: panning or noise over time, dynamic parameters, dissolving by age.
- Lit particles. They get a simple fixed light, not your scene's lights and shadows.
- Distortion and refraction, soft fading against nearby surfaces, light, decal and component renderers.
- Tube and multi-plane ribbons, which are drawn as one flat strip.
- Bloom, automatic and local exposure and level colour grading. They are off in the engine pictures too, so both sides stay comparable; in the game the effect can look brighter and softer.
- Effects that react to the level (collision, attached meshes, sounds). They run alone, far above it.
