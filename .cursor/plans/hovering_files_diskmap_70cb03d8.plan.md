---
name: Hovering Files diskmap
overview: In Files mode, keep each volume’s 2D diskmap on a 3.5" plane, but lift that plane above the true form-factor drive mesh (the same body Partitions mode already uses) and connect the two with a simple callout.
todos:
  - id: resolve-files-kind
    content: Resolve Files-mode volume kinds from physical disk media (and catalog aliases) so bodies match Partitions-mode form factors
    status: pending
  - id: hover-diskmap-mesh
    content: Add a 3.5" hovering diskmap plane, paint treemap/plan/labels onto it, and keep the true mesh as the body
    status: pending
  - id: callout-virtual-surface
    content: Add translucent plane rim and corner callout lines from the plane down to the drive mesh
    status: pending
  - id: retarget-picking-focus
    content: Retarget interaction, plan drops, tile picking, and focus framing to the diskmap plane
    status: pending
  - id: verify-files-partitions
    content: Verify Files mode hover/callout for NVMe, 2.5", and 3.5" drives, and that Partitions mode is unchanged
    status: pending
isProject: false
---

# Hovering Files-mode diskmap over true drive mesh

## Current behavior

Pho Disk Room lives in [`PhoFilesystemArchiver-rs/ui`](c:/Users/pho/repos/PhoFilesystemArchiver-rs/ui).

- **Files mode** creates every live volume as `kind: 'hdd35'` ([`ui/src/registry.ts`](c:/Users/pho/repos/PhoFilesystemArchiver-rs/ui/src/registry.ts), [`ui/src/main.ts`](c:/Users/pho/repos/PhoFilesystemArchiver-rs/ui/src/main.ts)). The diskmap is painted on the box top (`material index 2`) in [`ui/src/disk-object.ts`](c:/Users/pho/repos/PhoFilesystemArchiver-rs/ui/src/disk-object.ts).
- **Partitions mode** already sizes the body from physical media via `mediaToDiskKind()` in [`ui/src/partitions.ts`](c:/Users/pho/repos/PhoFilesystemArchiver-rs/ui/src/partitions.ts): NVMe → `nvme_m2`, SSD → `ssd_25`, otherwise `hdd35`. `diskDimensions()` already has 2.5" HDD/SSD and NVMe footprints.
- Picking, plan drops, focus framing, and tile hover all raycast `disk.boxMesh` and assume the map sits on that box top.

Partitions mode stays as it is: partition map remains on the true mesh top.

## Target look (Files mode)

Each Files-mode object stays one volume, as today.

- **Body:** true form-factor mesh (procedural box, or existing custom GLB if `modelPath` is set).
- **Diskmap:** thin plane the size of the current 3.5" HDD top (`HDD_WIDTH` × `HDD_DEPTH`), hovering above the body.
- **3.5" HDDs:** almost the same as now, with a small hover gap.
- **NVMe / 2.5" drives:** small true mesh underneath a still-readable 3.5" map.
- **Callout:** four faint leader lines from the plane corners down to the body top, plus a thin translucent rim so the plane reads as a virtual overlay.

Desk spawn spacing already uses 3.5" footprints, so the hovering maps keep the current layout.

```mermaid
flowchart TB
  subgraph filesObj [FilesModeDisk]
    Body["True form-factor mesh"]
    Plane["3.5in hovering diskmap plane"]
    Callout["Corner callout lines"]
    Body --> Callout
    Callout --> Plane
  end
  VolumeMount["Volume mount"] --> PhysDisk["Physical disk media"]
  PhysDisk --> Body
  Treemap["2D diskmap texture"] --> Plane
```

## Implementation

### 1. Resolve Files-mode form factor

In [`ui/src/main.ts`](c:/Users/pho/repos/PhoFilesystemArchiver-rs/ui/src/main.ts), after Files-mode disks exist, call `listPhysicalDisksWithPartitions()` and match each volume mount to its physical disk (same partition-mount lookup the backend already uses). Apply `updateDiskKind(disk, mediaToDiskKind(media))`.

Keep a saved catalog kind / custom GLB when present. Offline, WizTree, and remote disks with no physical media stay `hdd35`.

Also treat catalog aliases such as `hdd_35` in `diskDimensions()`.

### 2. Split body mesh from diskmap surface

In [`ui/src/disk-object.ts`](c:/Users/pho/repos/PhoFilesystemArchiver-rs/ui/src/disk-object.ts):

- Add `diskmapMesh` (thin box, 3.5" footprint, slight thickness) and `calloutLines`.
- Files-mode paint path (`setDiskTopTreemap`, labels, plan preview/overlay, building pulse) writes to the hovering plane, not the body top.
- Body top stays a plain drive material so the mesh type is visible.
- Custom GLBs stay visible underneath; hide the procedural body when a model is loaded, as today.
- Place the name sprite above the plane.
- `updateDiskKind()` resizes the body and repositions the plane/callout; the plane size stays 3.5".
- Dispose the new meshes in `disposeDiskObject()`.

Add `diskMapMesh(disk)` that returns the hovering plane in Files mode and `boxMesh` in Partitions mode.

### 3. Virtual surface and callout

Keep this cheap and readable:

- Plane: diskmap texture on top, slightly transparent side/rim, faint emissive edge.
- Callout: `LineSegments` from plane corners to the corresponding body-top corners (or nearest body-top points when the body is smaller). Lines ignore raycasts.
- 3.5" HDDs get short vertical ticks; NVMe gets longer splayed leaders.

### 4. Retarget picking, focus, and plan mode

Switch map hit-tests from `disk.boxMesh` to `diskMapMesh(disk)`:

- [`ui/src/interaction.ts`](c:/Users/pho/repos/PhoFilesystemArchiver-rs/ui/src/interaction.ts) — select / hover / drag
- [`ui/src/main.ts`](c:/Users/pho/repos/PhoFilesystemArchiver-rs/ui/src/main.ts) — focus tile hover, RMB pick, partition-tile activate
- [`ui/src/plan-room.ts`](c:/Users/pho/repos/PhoFilesystemArchiver-rs/ui/src/plan-room.ts) — drops and `tileCentroidWorld()` (use plane size and plane height)
- [`ui/src/scene.ts`](c:/Users/pho/repos/PhoFilesystemArchiver-rs/ui/src/scene.ts) — focus camera frames the 3.5" plane, not the smaller body
- [`ui/src/treemap-pick.ts`](c:/Users/pho/repos/PhoFilesystemArchiver-rs/ui/src/treemap-pick.ts) — keep +Y / UV mapping; the thin plane box preserves the current top-face UVs

Selection/hover chrome should highlight the plane; keep a lighter outline on the true mesh.

### 5. Mode switching

Files-mode objects keep the hovering plane while hidden during Partitions mode. Partition-mode objects remain body-only with the map on the mesh top. Unreadable Files-mode volumes that fall back to a partition overlay also paint that overlay on the hovering plane.

## Verification

Run Disk Room (`npm run tauri dev` from `PhoFilesystemArchiver-rs/ui`) and check:

- Files mode: NVMe and 2.5" SSDs show the small true mesh with a 3.5" map hovering above and callout lines.
- 3.5" HDDs look nearly unchanged.
- Focus, tile hover, plan drag, and disk drag still hit the map.
- Switching to Partitions mode still shows the current on-mesh partition maps.
