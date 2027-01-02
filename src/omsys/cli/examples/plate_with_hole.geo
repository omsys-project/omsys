// A plate of 200 mm by 100 mm with a hole. omsys reads the lengths of a .geo file as metres.
SetFactory("OpenCASCADE");
Rectangle(1) = {0, 0, 0, 0.2, 0.1};
Disk(2) = {0.1, 0.05, 0, 0.02};
BooleanDifference(3) = { Surface{1}; Delete; }{ Surface{2}; Delete; };

// A case names a region or a boundary by its physical group.
Physical Surface("plate") = {3};
e = 1e-6;
Physical Curve("left") = Curve In BoundingBox {-e, -e, -e, e, 0.1 + e, e};
Physical Curve("right") = Curve In BoundingBox {0.2 - e, -e, -e, 0.2 + e, 0.1 + e, e};
