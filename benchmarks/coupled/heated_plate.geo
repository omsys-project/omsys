// preCICE's flow over a heated plate: a channel 3.5 m long and 0.5 m high, and below it,
// from x = 0 to 1 m, a plate 0.25 m thick. They share the edge y = 0, 0 < x < 1 m.
SetFactory("OpenCASCADE");
Rectangle(1) = {-0.5, 0, 0, 0.5, 0.5};
Rectangle(2) = {0, 0, 0, 1, 0.5};
Rectangle(3) = {1, 0, 0, 2, 0.5};
Rectangle(4) = {0, -0.25, 0, 1, 0.25};
Coherence;
e = 1e-3;
Physical Surface("channel") = Surface In BoundingBox{-0.5 - e, -e, -e, 3 + e, 0.5 + e, e};
Physical Surface("solid") = Surface In BoundingBox{-e, -0.25 - e, -e, 1 + e, e, e};
Physical Curve("inlet") = Curve In BoundingBox{-0.5 - e, -e, -e, -0.5 + e, 0.5 + e, e};
Physical Curve("outlet") = Curve In BoundingBox{3 - e, -e, -e, 3 + e, 0.5 + e, e};
Physical Curve("top") = Curve In BoundingBox{-0.5 - e, 0.5 - e, -e, 3 + e, 0.5 + e, e};
Physical Curve("upstream") = Curve In BoundingBox{-0.5 - e, -e, -e, e, e, e};
Physical Curve("plate") = Curve In BoundingBox{-e, -e, -e, 1 + e, e, e};
Physical Curve("downstream") = Curve In BoundingBox{1 - e, -e, -e, 3 + e, e, e};
Physical Curve("bottom") = Curve In BoundingBox{-e, -0.25 - e, -e, 1 + e, -0.25 + e, e};
// Small elements along the plate, where the velocity and the temperature vary most.
plate() = Curve In BoundingBox{-e, -e, -e, 1 + e, e, e};
Field[1] = Distance;
Field[1].CurvesList = {plate()};
Field[1].Sampling = 200;
Field[2] = Threshold;
Field[2].InField = 1;
Field[2].SizeMin = 0.012;
Field[2].SizeMax = 0.08;
Field[2].DistMin = 0.02;
Field[2].DistMax = 0.3;
Background Field = 2;
