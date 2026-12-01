from collections import defaultdict


def sync_active_inventor_assembly() -> dict:
    """
    Connects directly to an open Autodesk Inventor session on Windows via COM API.
    Extracts active assembly/part components, exact instance counts, assigned materials,
    and physical mass (kg) without requiring manual file exports.
    """
    try:
        import win32com.client
    except ImportError as exc:
        raise RuntimeError(
            "pywin32 is not installed or you are running on a non-Windows cloud server. "
            "Run 'pip install pywin32' locally or upload an exported .step file instead."
        ) from exc

    try:
        inventor = win32com.client.GetActiveObject("Inventor.Application")
    except Exception as exc:
        raise RuntimeError(
            "Autodesk Inventor is not currently open. Open your .iam assembly or .ipt part in Inventor first."
        ) from exc

    doc = inventor.ActiveDocument
    if doc is None:
        raise RuntimeError("No active document is open inside Autodesk Inventor.")

    doc_name = doc.DisplayName
    # 12291 = kAssemblyDocumentObject, 12290 = kPartDocumentObject
    doc_type = doc.DocumentType

    part_summary: dict[str, dict] = defaultdict(lambda: {"quantity": 0, "material": "Generic", "mass_kg": 0.0})

    if doc_type == 12291:  # Assembly (.iam)
        occurrences = doc.ComponentDefinition.Occurrences
        for i in range(1, occurrences.Count + 1):
            occ = occurrences.Item(i)
            if occ.Suppressed:
                continue
            comp_def = occ.Definition
            part_name = comp_def.Document.DisplayName
            try:
                mat_name = comp_def.Material.Name
            except Exception:
                mat_name = "As-Modeled / Standard"
            try:
                mass_kg = round(float(comp_def.MassProperties.Mass), 4)
            except Exception:
                mass_kg = 0.0

            part_summary[part_name]["quantity"] += 1
            part_summary[part_name]["material"] = mat_name
            part_summary[part_name]["mass_kg"] = mass_kg

    elif doc_type == 12290:  # Single Part (.ipt)
        comp_def = doc.ComponentDefinition
        try:
            mat_name = comp_def.Material.Name
        except Exception:
            mat_name = "As-Modeled / Standard"
        try:
            mass_kg = round(float(comp_def.MassProperties.Mass), 4)
        except Exception:
            mass_kg = 0.0

        part_summary[doc_name]["quantity"] = 1
        part_summary[doc_name]["material"] = mat_name
        part_summary[doc_name]["mass_kg"] = mass_kg
    else:
        raise RuntimeError("Active Inventor file must be a 3D Part (.ipt) or Assembly (.iam).")

    extracted_parts = [
        {
            "part_name": name,
            "quantity": info["quantity"],
            "cad_assigned_material": info["material"],
            "unit_mass_kg": info["mass_kg"],
        }
        for name, info in part_summary.items()
    ]

    return {
        "source": "Autodesk Inventor Live COM Sync",
        "document_name": doc_name,
        "unique_part_count": len(extracted_parts),
        "parts": extracted_parts,
    }