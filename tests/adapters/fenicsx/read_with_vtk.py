"""Open a result file with VTK's VTKHDF reader, the one ParaView uses; print what it sees.

Run in the ``vtk`` environment. Prints JSON: the time steps, and for each step the
number of points and cells and the point arrays.
"""

import json
import sys

from vtkmodules.vtkCommonExecutionModel import vtkStreamingDemandDrivenPipeline
from vtkmodules.vtkIOHDF import vtkHDFReader

reader = vtkHDFReader()
reader.SetFileName(sys.argv[1])
reader.UpdateInformation()
info = reader.GetOutputInformation(0)
key = vtkStreamingDemandDrivenPipeline.TIME_STEPS()
times = list(info.Get(key)) if info.Has(key) else []
steps = []
for t in times or [None]:
    if t is None:
        reader.Update()
    else:
        reader.UpdateTimeStep(t)
    grid = reader.GetOutput()
    data = grid.GetPointData()
    arrays = [data.GetArrayName(i) for i in range(data.GetNumberOfArrays())]
    temperature = data.GetArray("temperature")
    steps.append(
        {
            "points": grid.GetNumberOfPoints(),
            "cells": grid.GetNumberOfCells(),
            "arrays": arrays,
            "range": list(temperature.GetRange()) if temperature is not None else None,
        }
    )
json.dump({"times": times, "steps": steps}, sys.stdout)
