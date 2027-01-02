// A layer of fluid 1 m deep on an elastic one of 0.5 m, both 0.5 m long. They share y = 0.
SetFactory("OpenCASCADE");
Rectangle(1) = {0, 0, 0, 0.5, 1};
Rectangle(2) = {0, -0.5, 0, 0.5, 0.5};
Coherence;
e = 1e-3;
Physical Surface("fluid") = Surface In BoundingBox{-e, -e, -e, 0.5 + e, 1 + e, e};
Physical Surface("solid") = Surface In BoundingBox{-e, -0.5 - e, -e, 0.5 + e, e, e};
Physical Curve("left") = Curve In BoundingBox{-e, -e, -e, e, 1 + e, e};
Physical Curve("right") = Curve In BoundingBox{0.5 - e, -e, -e, 0.5 + e, 1 + e, e};
Physical Curve("top") = Curve In BoundingBox{-e, 1 - e, -e, 0.5 + e, 1 + e, e};
Physical Curve("wet") = Curve In BoundingBox{-e, -e, -e, 0.5 + e, e, e};
Physical Curve("solid_left") = Curve In BoundingBox{-e, -0.5 - e, -e, e, e, e};
Physical Curve("solid_right") = Curve In BoundingBox{0.5 - e, -0.5 - e, -e, 0.5 + e, e, e};
Physical Curve("bed") = Curve In BoundingBox{-e, -0.5 - e, -e, 0.5 + e, -0.5 + e, e};
