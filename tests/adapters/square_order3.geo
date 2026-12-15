// The unit square meshed with cubic triangles, an order the schema's mesh.order does not offer.
SetFactory("OpenCASCADE");
Rectangle(1) = {0, 0, 0, 1, 1};
Physical Surface("domain") = {1};
Physical Curve("xmin") = {4};
Mesh.ElementOrder = 3;
