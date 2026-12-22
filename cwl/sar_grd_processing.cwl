#!/usr/bin/env cwl-runner
cwlVersion: v1.2
class: CommandLineTool
doc: |
  Retrieve an entire Sentinel-1 GRD SAFE in native radar geometry for SNAP.
  The STAC data asset is a ZIP containing the unchanged product files.
baseCommand: [python3, -m, sar.sar_grd_processing]
requirements:
  DockerRequirement:
    dockerPull: ghcr.io/cloudinsar/openeo_insar:grd-local
  NetworkAccess:
    networkAccess: true
  ResourceRequirement:
    ramMin: 13000
    tmpdirMin: 8192
    outdirMin: 8192
inputs:
  product_name:
    type: string
    doc: Exact CDSE Sentinel-1 GRD product name including .SAFE
    inputBinding:
      position: 1
  region:
    type: string?
    doc: Optional SNAP pixel subset x,y,width,height (zero-based). Adds an amplitude TIFF.
    inputBinding:
      prefix: --region
  polarization:
    type:
      type: enum
      symbols: [VV, VH, HH, HV]
    default: VV
    doc: Polarization for the optional subset. The original SAFE always retains all channels.
    inputBinding:
      prefix: --polarization
outputs:
  output_results:
    type: Directory
    outputBinding:
      glob: results
