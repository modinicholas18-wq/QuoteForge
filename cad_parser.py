import re
from collections import Counter


def parse_step_cad_file(file_bytes: bytes, filename: str = "assembly.step") -> dict:
    """
    Parses an ISO 10303-21 (.step / .stp) 3D CAD assembly file in pure Python.
    Extracts:
      - Unique component/part names (PRODUCT entities)
      - Exact assembly instance counts (NEXT_ASSEMBLY_USAGE_OCCURRENCE)
      - Assigned CAD materials (MATERIAL_DESIGNATION & PROPERTY_DEFINITION chains)
      - Overall 3D bounding-box envelope in millimeters (CARTESIAN_POINT coordinates)
    """
    raw_text = file_bytes.decode("utf-8", errors="ignore")

    # Collapse multi-line STEP statements into single statements ending with ';'
    data_section = raw_text.split("DATA;", 1)[-1]
    collapsed = re.sub(r"\s+", " ", data_section)

    entities: dict[str, tuple[str, str]] = {}
    for match in re.finditer(r"#(\d+)\s*=\s*([A-Z0-9_]+)\s*\((.*?)\)\s*;", collapsed):
        ent_id, ent_type, args = match.groups()
        entities[ent_id] = (ent_type, args)

    # 1. Map PRODUCT_DEFINITION -> PRODUCT_DEFINITION_FORMATION -> PRODUCT
    products: dict[str, str] = {}
    for ent_id, (ent_type, args) in entities.items():
        if ent_type == "PRODUCT":
            str_match = re.search(r"'([^']*)'", args)
            part_name = str_match.group(1).strip() if str_match else f"Part_{ent_id}"
            products[ent_id] = part_name

    pdf_to_product: dict[str, str] = {}
    for ent_id, (ent_type, args) in entities.items():
        if ent_type in (
            "PRODUCT_DEFINITION_FORMATION",
            "PRODUCT_DEFINITION_FORMATION_WITH_SPECIFIED_SOURCE",
        ):
            refs = re.findall(r"#(\d+)", args)
            for ref in refs:
                if ref in products:
                    pdf_to_product[ent_id] = ref
                    break

    pd_to_product: dict[str, str] = {}
    for ent_id, (ent_type, args) in entities.items():
        if ent_type == "PRODUCT_DEFINITION":
            refs = re.findall(r"#(\d+)", args)
            for ref in refs:
                if ref in pdf_to_product:
                    pd_to_product[ent_id] = pdf_to_product[ref]
                    break

    # 2. Count assembly occurrences (NEXT_ASSEMBLY_USAGE_OCCURRENCE)
    child_counts: Counter = Counter()
    parent_ids: set[str] = set()
    for ent_id, (ent_type, args) in entities.items():
        if ent_type == "NEXT_ASSEMBLY_USAGE_OCCURRENCE":
            refs = re.findall(r"#(\d+)", args)
            if len(refs) >= 2:
                parent_pd, child_pd = refs[0], refs[1]
                if parent_pd in pd_to_product:
                    parent_ids.add(pd_to_product[parent_pd])
                if child_pd in pd_to_product:
                    child_counts[pd_to_product[child_pd]] += 1

    # 3. Extract assigned CAD materials (AP214 / AP242 material chains)
    rep_item_text: dict[str, str] = {}
    for ent_id, (ent_type, args) in entities.items():
        if ent_type == "DESCRIPTIVE_REPRESENTATION_ITEM":
            strings = re.findall(r"'([^']*)'", args)
            if len(strings) >= 2:
                rep_item_text[ent_id] = strings[1].strip()
            elif strings:
                rep_item_text[ent_id] = strings[0].strip()

    rep_to_material: dict[str, str] = {}
    for ent_id, (ent_type, args) in entities.items():
        if ent_type == "REPRESENTATION":
            refs = re.findall(r"#(\d+)", args)
            for ref in refs:
                if ref in rep_item_text and rep_item_text[ref]:
                    rep_to_material[ent_id] = rep_item_text[ref]
                    break

    prop_def_to_pd: dict[str, str] = {}
    for ent_id, (ent_type, args) in entities.items():
        if ent_type == "PROPERTY_DEFINITION":
            refs = re.findall(r"#(\d+)", args)
            for ref in refs:
                if ref in pd_to_product:
                    prop_def_to_pd[ent_id] = pd_to_product[ref]
                    break

    product_materials: dict[str, str] = {}
    for ent_id, (ent_type, args) in entities.items():
        if ent_type == "PROPERTY_DEFINITION_REPRESENTATION":
            refs = re.findall(r"#(\d+)", args)
            if len(refs) >= 2:
                prop_ref, rep_ref = refs[0], refs[1]
                if prop_ref in prop_def_to_pd and rep_ref in rep_to_material:
                    mat = rep_to_material[rep_ref]
                    if mat.lower() not in ("material", "material property", ""):
                        product_materials[prop_def_to_pd[prop_ref]] = mat
        elif ent_type == "MATERIAL_DESIGNATION":
            str_match = re.search(r"'([^']*)'", args)
            refs = re.findall(r"#(\d+)", args)
            if str_match and str_match.group(1).strip():
                mat_name = str_match.group(1).strip()
                for ref in refs:
                    if ref in pd_to_product:
                        product_materials[pd_to_product[ref]] = mat_name

    # 4. Compute 3D bounding-box envelope from CARTESIAN_POINT vertices
    xs, ys, zs = [], [], []
    for ent_type, args in entities.values():
        if ent_type == "CARTESIAN_POINT":
            coord_match = re.search(
                r"\(\s*([-+0-9.eE]+)\s*,\s*([-+0-9.eE]+)\s*,\s*([-+0-9.eE]+)\s*\)",
                args,
            )
            if coord_match:
                try:
                    xs.append(float(coord_match.group(1)))
                    ys.append(float(coord_match.group(2)))
                    zs.append(float(coord_match.group(3)))
                except ValueError:
                    pass

    if xs and ys and zs:
        bbox = {
            "length_x_mm": round(max(xs) - min(xs), 1),
            "width_y_mm": round(max(ys) - min(ys), 1),
            "height_z_mm": round(max(zs) - min(zs), 1),
        }
    else:
        bbox = {"length_x_mm": 0.0, "width_y_mm": 0.0, "height_z_mm": 0.0}

    # 5. Assemble clean BOM rows (exclude top-level root assembly container if sub-parts exist)
    extracted_parts = []
    for prod_id, prod_name in products.items():
        if prod_id in parent_ids and prod_id not in child_counts and len(products) > 1:
            continue
        qty = child_counts[prod_id] if child_counts[prod_id] > 0 else 1
        assigned_mat = product_materials.get(
            prod_id, "Not embedded in STEP (infer from part geometry/name)"
        )
        extracted_parts.append(
            {
                "part_name": prod_name,
                "quantity": qty,
                "cad_assigned_material": assigned_mat,
            }
        )

    return {
        "source_file": filename,
        "total_step_entities": len(entities),
        "unique_part_count": len(extracted_parts),
        "bounding_box_mm": bbox,
        "parts": extracted_parts,
    }