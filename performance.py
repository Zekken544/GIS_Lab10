"""Буфер, зэрэгцээ боловсруулалт болон орон зайн индексийн хэмжилт."""
import argparse
import csv
import math
import os
import platform
import random
import struct
import sys
import time
from concurrent.futures import ThreadPoolExecutor, ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
from xml.sax.saxutils import escape

REC = struct.Struct("<idd")
HEADER = struct.Struct("<i")
CALLS = 0


def write_points(path,n,seed=1):
    rnd = random.Random(seed)
    with open(path,"wb") as stream:
        stream.write(HEADER.pack(n))
        for i in range(n):
            stream.write(REC.pack(i,rnd.uniform(0,1000),rnd.uniform(0,1000)))


def read_buffered(path):
    data = Path(path).read_bytes()
    n, = HEADER.unpack_from(data)
    if n < 0 or len(data) != 4+n*REC.size:
        raise ValueError("Файлын урт зөрүүтэй.")
    return [REC.unpack_from(data,4+i*REC.size) for i in range(n)]


def read_unbuffered(path):
    with open(path,"rb",buffering=0) as stream:
        n, = HEADER.unpack(stream.read(4))
        if n < 0 or os.fstat(stream.fileno()).st_size != 4+n*REC.size:
            raise ValueError("Файлын урт зөрүүтэй.")
        points = []
        for i in range(n):
            stream.seek(4+i*REC.size)
            points.append(REC.unpack(stream.read(REC.size)))
        return points


@dataclass(frozen=True)
class BBox:
    minx: float
    miny: float
    maxx: float
    maxy: float

    @classmethod
    def of_segment(cls,s):
        (x,y),(u,v) = s
        return cls(min(x,u),min(y,v),max(x,u),max(y,v))

    def intersects(self,o):
        return not (self.minx>o.maxx or self.maxx<o.minx or self.miny>o.maxy or self.maxy<o.miny)


def orient(a,b,c):
    return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])


def seg_intersect(s,t):
    """Хэрчмийн дотоод огтлолцлыг тоолно."""
    global CALLS
    CALLS += 1
    a,b = s
    c,d = t
    return orient(a,b,c)*orient(a,b,d)<0 and orient(c,d,a)*orient(c,d,b)<0


def random_segments(n,seed):
    rnd = random.Random(seed)
    segments = []
    for _ in range(n):
        x,y = rnd.uniform(0,1000),rnd.uniform(0,1000)
        segments.append(((x,y),(x+rnd.uniform(-60,60),y+rnd.uniform(-60,60))))
    return segments


def count_intersections(A,B,use_bbox):
    global CALLS
    CALLS = 0
    boxes = [BBox.of_segment(t) for t in B] if use_bbox else []
    count = 0
    for s in A:
        if use_bbox:
            frame = BBox.of_segment(s)
            candidates = (t for t,box in zip(B,boxes) if frame.intersects(box))
        else:
            candidates = B
        count += sum(seg_intersect(s,t) for t in candidates)
    return count,CALLS


class GridIndex:
    def __init__(self,cell):
        if cell <= 0:
            raise ValueError("Нүдний хэмжээ эерэг байна.")
        self.cell = cell
        self.cells = {}

    def keys(self,b):
        for i in range(math.floor(b.minx/self.cell), math.floor(b.maxx/self.cell)+1):
            for j in range(math.floor(b.miny/self.cell), math.floor(b.maxy/self.cell)+1):
                yield i,j

    def insert(self,idx,bbox):
        for key in self.keys(bbox):
            self.cells.setdefault(key,[]).append(idx)

    def query(self,bbox):
        return {i for key in self.keys(bbox) for i in self.cells.get(key,())}


def count_with_index(A,B,cell):
    global CALLS
    CALLS = 0
    index = GridIndex(cell)
    boxes = [BBox.of_segment(t) for t in B]
    for i,box in enumerate(boxes):
        index.insert(i,box)
    count = 0
    for s in A:
        box = BBox.of_segment(s)
        count += sum(seg_intersect(s,B[i]) for i in index.query(box) if box.intersects(boxes[i]))
    return count,CALLS


def slow_task(i,delay=.01):
    time.sleep(delay)
    return i


def cpu_task(i):
    return sum(k*k for k in range(200000))+i


def run_sequential(n=100,task=slow_task):
    return sum(task(i) for i in range(n))


def run_threads(n=100,workers=10,task=slow_task):
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return sum(pool.map(task,range(n)))


def run_processes(n=100,workers=4,task=cpu_task):
    with ProcessPoolExecutor(max_workers=workers) as pool:
        return sum(pool.map(task,range(n)))


def timed(fn,*args):
    start = time.perf_counter()
    result = fn(*args)
    return result,time.perf_counter()-start


def save_table(path,rows,header=("Арга","Секунд","Үр дүн","Геометрийн шалгалт")):
    with Path(path).open("w",encoding="utf-8-sig",newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(header)
        writer.writerows(rows)


def chart(path,rows,title):
    maximum = max(row[1] for row in rows) or 1
    body = [f'<svg xmlns="http://www.w3.org/2000/svg" width="900" height="{75+30*len(rows)}">',
            '<rect width="100%" height="100%" fill="white"/>',
            f'<g font-family="sans-serif"><text x="16" y="27" font-size="18">{escape(title)}</text>']
    for i,(label,seconds,*_) in enumerate(rows):
        y = 55+30*i
        width = seconds/maximum*500
        body.extend([f'<text x="16" y="{y}">{escape(label)}</text>',
                     f'<rect x="240" y="{y-13}" width="{width:.3f}" height="16" fill="#247b79"/>',
                     f'<text x="{248+width:.2f}" y="{y}">{seconds:.4f} с</text>'])
    Path(path).write_text("".join(body)+"</g></svg>",encoding="utf-8")


def machine():
    if sys.platform=="win32":
        import ctypes
        class Memory(ctypes.Structure):
            _fields_ = [("length",ctypes.c_uint32),("load",ctypes.c_uint32),
                        *[(k,ctypes.c_uint64) for k in ("total","avail","page","free","virtual","vfree","extra")]]
        memory = Memory()
        memory.length = ctypes.sizeof(memory)
        ram = memory.total if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(memory)) else None
    elif hasattr(os,"sysconf") and "SC_PHYS_PAGES" in os.sysconf_names:
        ram = os.sysconf("SC_PAGE_SIZE")*os.sysconf("SC_PHYS_PAGES")
    else:
        ram = None
    size = f"{ram/2**30:.1f} GiB" if ram else "тодорхойгүй"
    return f"{platform.platform()} | CPU: {platform.processor() or platform.machine()} | RAM: {size}"


def benchmark(out,disk,io_only):
    out.mkdir(parents=True,exist_ok=True)
    (out/"machine.txt").write_text(machine()+"\nДиск: "+disk+"\nPython: "+sys.version,encoding="utf-8")
    rows = []
    with TemporaryDirectory(dir=out) as tmp:
        target = Path(tmp)/"points.bin"
        write_points(target,20000)
        sample = read_buffered(target)
        assert target.stat().st_size==400004 and sample==read_unbuffered(target)
        raw = []
        methods = [("Буфертэй",read_buffered),("Бичлэгээр",read_unbuffered)]
        for i in range(5):
            for label,fn in (methods if i%2==0 else methods[::-1]):
                data,seconds = timed(fn,target)
                assert data==sample
                raw.append((label,seconds,len(data),i+1))
        save_table(out/"io_runs.csv",raw,("Арга","Секунд","Бичлэг","Давталт"))
        for label,_ in methods:
            rows.append((label,mean(r[1] for r in raw if r[0]==label),20000,""))
    if not io_only:
        assert BBox(0,0,2,2).intersects(BBox(2,2,3,3))
        assert not BBox(0,0,2,2).intersects(BBox(2.1,0,3,1))
        A,B = random_segments(1000,1),random_segments(1000,2)
        spatial = []
        for name,fn,arg in [("Бүх хос",count_intersections,False),("Хүрээ",count_intersections,True),
                            *[(f"Тор {s}",count_with_index,s) for s in (10,50,100,250,1000)]]:
            (n,calls),seconds = timed(fn,A,B,arg)
            assert (n,calls)==(1329,1000000 if arg is False else 3452)
            spatial.append((name,seconds,n,calls))
        rows.extend(spatial)
        save_table(out/"spatial.csv",spatial)
        chart(out/"grid.svg",spatial[2:],"Торны нүдний хэмжээ ба хугацаа")
        print("Хамгийн хурдан тор:",min(spatial[2:],key=lambda row:row[1])[:2])
        for task,label in [(slow_task,"I/O"),(cpu_task,"CPU")]:
            base,seconds = timed(run_sequential,100,task)
            rows.append((label+" дараалсан",seconds,base,""))
            result,seconds = timed(run_threads,100,10,task)
            assert result==base and (task!=slow_task or result==4950)
            rows.append((label+" 10 thread",seconds,result,""))
            if task==cpu_task:
                result,seconds = timed(run_processes,100,4,task)
                assert result==base
                rows.append(("CPU 4 процесс",seconds,result,""))
    save_table(out/"benchmarks.csv",rows)
    for row in rows:
        print(row[0],f"{row[1]:.5f} с",row[2:])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out",type=Path,default=Path(__file__).resolve().parent/"results")
    parser.add_argument("--disk",default="төрлийг тэмдэглээгүй")
    parser.add_argument("--io-only",action="store_true")
    args = parser.parse_args()
    benchmark(args.out,args.disk,args.io_only)
