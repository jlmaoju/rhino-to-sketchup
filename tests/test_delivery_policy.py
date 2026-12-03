"""Synthetic native roundtrip tests for the delivery preflight."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SRC = Path(__file__).resolve().parents[1] / 'src'
sys.path.insert(0, str(SRC))
from runtime import rhino3dm as rh
from delivery_policy import clean
from inspect_skp import inspect

def fixture(path):
    model=rh.File3dm()
    model.Settings.ModelUnitSystem = rh.UnitSystem.Millimeters
    def layer(name, shown=True):
        lay=rh.Layer();lay.Name=name;lay.Visible=shown
        return model.Layers.Add(lay)
    def attrs(index, name=''):
        a=rh.ObjectAttributes();a.LayerIndex=index;a.Name=name
        return a
    solid_layer=layer('Stair stringers')
    reference_layer=layer('CAD reference',False)
    group=rh.Group();group.Name='Group_20';model.Groups.Add(group);gi=model.Groups[0].Index
    a=attrs(solid_layer,'Brep_fa0447ff');a.AddToGroup(gi)
    box=rh.Brep.CreateFromBox(rh.Box(rh.BoundingBox(rh.Point3d(0,0,0),rh.Point3d(120,80,40))))
    model.Objects.AddBrep(box,a)
    line=rh.LineCurve(rh.Point3d(0,0,0),rh.Point3d(120,0,0))
    model.Objects.AddCurve(line,attrs(reference_layer,'PolylineCurve_ee04d084'))
    def define(name,gs,aa):
        idx=model.InstanceDefinitions.Add(name,'','','',rh.Point3d(0,0,0),tuple(gs),tuple(aa))
        assert idx >= 0
        return model.InstanceDefinitions[idx].Id
    orphan=define('*A24',[line],[attrs(reference_layer)])
    mixed=define('U474 (Wall Type 250)',[box,line],[attrs(solid_layer,'Wall core'),attrs(reference_layer)])
    for i,did in enumerate((orphan,mixed,mixed)):
        model.Objects.AddInstanceObject(rh.InstanceReference(did,rh.Transform.Translation(200*(i+1),0,0)),attrs(solid_layer))
    assert model.Write(str(path),8)

class DeliveryPolicyTests(unittest.TestCase):
    def test_generated_and_authored_names(self):
        for x in ('*A24','Group_20','Brep_998f0279','PolylineCurve_ee04d084','群组 b2286a4e9dd74636be37f161caaab5fd','Component#12'):
            self.assertEqual(clean(x),'',x)
        self.assertEqual(clean('U474 (Wall Type 250)'),'Wall Type 250')
        self.assertEqual(clean('OUT STAIR'),'OUT STAIR')

    def test_native_preflight_keep_and_omit(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td); source=p/'input.3dm';fixture(source);original=source.read_bytes()
            convert=SRC/'convert.py'
            def cli(*args):
                return subprocess.run([sys.executable,'-B',str(convert),str(source),*map(str,args)],
                                      capture_output=True,text=True,encoding='utf-8')
            pre=cli('--preflight');self.assertEqual(pre.returncode,0,pre.stderr)
            inv=json.loads(pre.stdout);self.assertEqual(inv['by_layer'],{'CAD reference':3})
            self.assertEqual(inv['inside_definitions'],2)
            self.assertTrue(all(r['source_hidden'] for r in inv['objects']))
            out=p/'pending.skp';blocked=cli('-o',out)
            self.assertEqual(blocked.returncode,2);self.assertFalse(out.exists())
            self.assertFalse((p/'pending_检查').exists())
            self.assertEqual(json.loads(blocked.stdout)['status'],'needs_linework_decision')
            for mode in ('keep','omit'):
                out=p/(mode+'.skp');run=cli('-o',out,'--linework',mode)
                self.assertEqual(run.returncode,0,run.stdout+run.stderr)
                report=json.loads((p/(mode+'_检查')/'转换报告.json').read_text(encoding='utf-8'))
                result=inspect(out)
                self.assertTrue(report['verification']['passed'])
                self.assertEqual(len(result['definitions']),2 if mode=='keep' else 1)
                self.assertIn('Wall Type 250',[d['name'] for d in result['definitions'].values()])
                self.assertEqual(len(report['delivery_linework']['omitted_object_ids']),0 if mode=='keep' else 4)
                self.assertEqual(len([x for x in result['root'] if x['kind']=='instance']),3 if mode=='keep' else 2)
                group=next(x for x in result['root'] if x['kind']=='rhino_group')
                self.assertEqual(group['name'],'Stair stringers')
                self.assertEqual(group['children'][0]['name'],'Stair stringers')
                self.assertEqual(source.read_bytes(),original)
