"""Нэг сая хосын шалгалт, R-мод ба шэйп файлын QIX индекс."""
import os
import sys
import time
from pathlib import Path
from tempfile import mkdtemp
from qgis.core import QgsVectorLayer,QgsFeature,QgsPointXY,QgsGeometry,QgsSpatialIndex,QgsProject
import processing

root = Path(__file__).resolve().parent
sys.path.insert(0,str(root))
from performance import random_segments,chart,save_table,count_intersections,count_with_index,timed

out = Path(mkdtemp(prefix="qgis10-",dir=root))


def make_layer(segments,name):
    layer = QgsVectorLayer("LineString?crs=EPSG:32648&field=segid:integer",name,"memory")
    feats = []
    for i,(a,b) in enumerate(segments):
        f = QgsFeature(layer.fields())
        f.setAttributes([i])
        f.setGeometry(QgsGeometry.fromPolylineXY([QgsPointXY(*a),QgsPointXY(*b)]))
        feats.append(f)
    layer.dataProvider().addFeatures(feats)
    layer.updateExtents()
    QgsProject.instance().addMapLayer(layer)
    return layer


def qgis_count(rivers,roads,indexed):
    start = time.perf_counter()
    geoms = {f.id():f.geometry() for f in roads.getFeatures()}
    index = QgsSpatialIndex(roads.getFeatures()) if indexed else None
    count = calls = 0
    for f in rivers.getFeatures():
        geometry = f.geometry()
        ids = index.intersects(geometry.boundingBox()) if indexed else geoms
        for idx in ids:
            count += int(geometry.intersects(geoms[idx]))
            calls += 1
    return time.perf_counter()-start,count,calls


def compare_processing(rivers,roads):
    copies = []
    for src,name in [(rivers,"rivers"),(roads,"roads")]:
        path = out/(name+".shp")
        processing.run("native:savefeatures",{"INPUT":src,"OUTPUT":str(path)})
        # Шинээр үүсгэсэн туршилтын хуулбар дээр эхний хэмжилтийг индексгүй хийнэ.
        if path.with_suffix(".qix").exists():
            path.with_suffix(".qix").unlink()
        copies.append(path)
    rows = []
    before = {}
    for indexed in (False,True):
        layers = [QgsVectorLayer(str(p),p.stem,"ogr") for p in copies]
        if indexed:
            for layer,path in zip(layers,copies):
                processing.run("native:createspatialindex",{"INPUT":layer})
                if not path.with_suffix(".qix").exists():
                    raise RuntimeError("QIX үүссэнгүй: "+str(path))
        for alg,params in [
                ("joinattributesbylocation",{"JOIN":layers[1],"PREDICATE":[0],"METHOD":0,"DISCARD_NONMATCHING":True}),
                ("lineintersections",{"INTERSECT":layers[1]})]:
            start = time.perf_counter()
            result = processing.run("native:"+alg,dict(params,INPUT=layers[0],OUTPUT="memory:"))["OUTPUT"]
            seconds = time.perf_counter()-start
            n = result.featureCount()
            if indexed:
                assert n==before[alg]
            else:
                before[alg] = n
            rows.append((alg+(" + QIX" if indexed else " (индексгүй)"),seconds,n,""))
    return rows


A,B = random_segments(1000,1),random_segments(1000,2)
rivers,roads = make_layer(A,"Гол"),make_layer(B,"Зам")
rows = []
for name,fn,arg in [("Python бүх хос",count_intersections,False),("Python хүрээ",count_intersections,True),
                    ("Python тор 100",count_with_index,100)]:
    (n,calls),seconds = timed(fn,A,B,arg)
    rows.append((name,seconds,n,calls))
for indexed in (False,True):
    seconds,n,calls = qgis_count(rivers,roads,indexed)
    assert (n,calls)==(1329,3452 if indexed else 1000000)
    rows.append(("QGIS R-мод" if indexed else "QGIS бүх хос",seconds,n,calls))
save_table(out/"combined.csv",rows)
chart(out/"combined.svg",rows,"Нэг сая хос хэрчмийн огтлолцол")
print("Хамгийн богино хугацаа:",min(rows,key=lambda r:r[1])[:2])

external = [os.environ.get(k) for k in ("LAB11_RIVERS","LAB11_ROADS")]
if any(external) and not all(external):
    raise ValueError("11-р лабын хоёр давхаргын замыг хоёуланг тохируулна уу.")
if all(external):
    sources = [QgsVectorLayer(p,Path(p).stem,"ogr") for p in external]
    if not all(layer.isValid() for layer in sources):
        raise ValueError("Оролтын давхарга уншигдсангүй.")
else:
    sources = [rivers,roads]
(out/"source.txt").write_text("\n".join(external) if all(external) else "Жишээ давхарга, seed 1 ба 2.",encoding="utf-8")
save_table(out/"processing.csv",compare_processing(*sources))
print("Хүснэгт, график, индекс бүхий шэйп файл:",out)
