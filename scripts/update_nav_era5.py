"""Helper to register ERA5 view in navigation modules."""
import sys

def update_route_targets():
    path = "navigation/route_targets.py"
    with open(path, "r", encoding="utf-8") as f:
        text = f.read()
    
    target = '"views_forecast/4_NVIDIA_FourCastNet_Tahmin.py",'
    addition = '\n    "🗺️ ERA5 İklim & Rüzgar Sapma Haritası": "views_forecast/5_ERA5_Ruzgar_Sapma_Haritasi.py",'
    if target in text and "5_ERA5_Ruzgar_Sapma_Haritasi" not in text:
        text = text.replace(target, target + addition)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        print("route_targets.py updated.")
    else:
        print("route_targets already updated or target missing.")

def update_sidebar():
    path = "navigation/sidebar.py"
    with open(path, "r", encoding="utf-8") as f:
        text = f.read()

    target_menu = '"🌐 NVIDIA FourCastNet (AI Global Tahmin)"'
    addition_menu = '"🌐 NVIDIA FourCastNet (AI Global Tahmin)",\n            "🗺️ ERA5 İklim & Rüzgar Sapma Haritası"'

    # Update fc_menu_items and _FC_GROUPS
    if target_menu in text and "ERA5" not in text:
        text = text.replace(target_menu, addition_menu)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        print("sidebar.py updated.")
    else:
        print("sidebar already updated or target missing.")

if __name__ == "__main__":
    update_route_targets()
    update_sidebar()
