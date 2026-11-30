"""EXPERIMENT (not part of the deployable flow): builds DEBUG copies of the packaged app with raas.xml patched, then runs one RaaS
staging request per variant against the synthetic stub in a private Mule runtime copy and prints status, error text and JVM samples.
The debug copies drop artifact.ast (Mule loads the pre-parsed AST, so XML edits are otherwise ignored) and expose error.description in the
response ONLY for synthetic data. Never deploy these jars. Usage (env as for tests/local_runtime_raas.py):
  python tests/experiments/raas_stream_variants.py <rows> <heap_mb> <variant> [<variant> ...]
Variants: v0_pass1_only, v0b_pass1_explicit, v1_baseline, v1b_explicit_both, v2_read_streaming (known to fail: read() needs String|Binary).
Reproduces the 30 Nov 2026 findings: see docs/raas-ingestion-design.md section 5A."""
import zipfile,sys,glob,os,json,re
ROOT=os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0,os.path.join(ROOT,'tests'))
S=os.environ.get('FINANCE_EXPERIMENT_DIR') or __import__('tempfile').mkdtemp(prefix='raas-variants-')
def build(name, patches):
    src=glob.glob(os.path.join(ROOT,'target','*-mule-application.jar'))[0]
    zin=zipfile.ZipFile(src); path=S+'/'+name+'.jar'; zout=zipfile.ZipFile(path,'w',zipfile.ZIP_DEFLATED)
    for it in zin.infolist():
        if it.filename.endswith('artifact.ast'): continue
        data=zin.read(it.filename)
        if it.filename=='raas.xml':
            t=data.decode().replace(chr(13)+chr(10),chr(10))
            t=t.replace('<set-variable variableName="safeErrorCode" value="#[error.errorType.namespace ++ \':\' ++ error.errorType.identifier]"/>','<set-variable variableName="safeErrorCode" value="#[error.errorType.namespace ++ \':\' ++ error.errorType.identifier ++ \' DEBUG \' ++ (error.description default \'\')]"/>',1)
            for a,b in patches:
                assert a in t,a
                t=t.replace(a,b,1)
            data=t.encode()
        zout.writestr(it,data)
    zout.close(); return path
FE='<foreach collection="#[payload.DataSet]"'
NL=chr(10)
PASS1='<ee:set-variable variableName="envelope"><![CDATA[%dw 2.0'+NL+'output application/java'
EXP=PASS1.replace('%dw 2.0'+NL,'%dw 2.0'+NL+'input payload application/json streaming=true'+NL)
variants={
 'v0b_pass1_explicit':[(FE,'<foreach collection="#[[]]"'),(PASS1,EXP)],
 'v1b_explicit_both':[(PASS1,EXP)],
 'v0_pass1_only':[(FE,'<foreach collection="#[[]]"')],
 'v1_baseline':[],
 'v2_read_streaming':[(FE,'<foreach collection="#[read(payload, \'application/json\', {streaming: true}).DataSet]"')],
}
rows=int(sys.argv[1]); heap=int(sys.argv[2]); names=sys.argv[3:]
import local_runtime_acceptance as base
for n in names:
    os.environ['FINANCE_MULE_JAR']=build(n,variants[n]); base.JAR=os.environ['FINANCE_MULE_JAR']
    import local_runtime_raas as r
    r.base.JAR=base.JAR
    env=r.Environment(r.synthetic(rows,'full'),{'raas.chunkRows':2000},heap_mb=heap)
    try:
        res,summ=env.mule.measure_during(lambda: env.post())
        print(n, res[0], res[2][:420].replace('\n',' '), json.dumps(summ), 'OOM' if 'OutOfMemory' in env.mule.tail(8000) else '', flush=True)
    finally: env.close()
