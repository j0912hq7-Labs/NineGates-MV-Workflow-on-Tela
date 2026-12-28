"""Read-only checks for a workspace that holds a finished project and both frozen A/B records.

It needs `archive\\audit\\current` (two paired A/B runs) and a project with story.json, song.json and
looks.json. A fresh clone has none of these, so it says so and exits with 2. On a fresh clone run
`system\\skills\\live-action-mv\\evals\\run_evals.py --deterministic-only --sandbox` instead.
"""
from pathlib import Path
import sys,json,itertools
sys.path.insert(0,str(Path(__file__).resolve().parent))
import lmv
import sheet
from lmv import ROOT,read,sha,require,asset,recipe,PROFILES
from cuts import compile_cuts

PROJECT = ROOT / 'projects/DEMO-R1'  # the film whose old songs and prompts these fixed numbers belong to

def expect_stop(fn,*args):
    try:fn(*args)
    except (ValueError,OSError,KeyError):return
    raise AssertionError('Expected refusal: '+str(args)[:90])

def recipe_grid():
    seen={}
    for profile,mode,cache,control in itertools.product(PROFILES,['direct','x2','split','super'],['off','liteca','spectral','spark','dna'],[False,True]):
        allowed=(not control and ((cache=='off' and (mode in ('direct','x2') or (mode=='split' and profile not in ('any4','lite4')) or (mode=='super' and profile=='base16'))) or
                 (cache!='off' and mode=='direct' and profile in ('base16','base25')))) or (control and profile=='base16' and cache=='off' and mode in ('direct','x2'))
        try:
            steps,sm,shift,lora,knots,n,w,h,W,H=recipe(profile,mode,cache,control)
            got=True
        except ValueError:got=False
        assert allowed==got,(profile,mode,cache,control)
        if got:
            assert not lora or asset(lora).is_file()
            if knots:
                floats=[float(k)for k in knots.split(',')]
                assert len(floats)==steps+1 and floats[0]==1 and floats[-1]==0 and all(x>y for x,y in zip(floats,floats[1:]))
            if mode in ('split','super'):assert 0<n<steps and W>=1920 and H>=1088
        seen['/'.join([profile,mode,cache,'control'if control else 'free'])]=got
    return seen

def review_archives():
    folder=ROOT/'archive/audit/current'
    outcomes=[]
    for prefix,seed,segment in [('Hook',138021,'hook'),('Verse',413592,'verse')]:
        proof=read(folder/(prefix+'Std')/('paired-'+prefix+'V3.json'))
        assert proof['only_changed']==['--checkpoint','-o']
        assert proof['checkpoints'][0]==lmv.DB['assets']['video.h3']['sha256']
        assert proof['checkpoints'][1]==read(ROOT/'system/config/challenger.json')['sha256']
        payload=proof['context']
        for ii,model in enumerate(('Std','V3')):
            path=folder/(prefix+model)
            run=read(path/'run.json')
            q=read(path/'qa.json')
            row=read(path/'result.json')
            intent=read(path/'plan.json')
            args=intent['argv'].copy()
            assert run['returncode']==0 and not run['stop']
            assert not q['approval'] and not q['invalid'] and q['source']==segment and q['frame_count']==107
            assert q['input_sha256']==row['final_sha256'] and q['csv_sha256']==sha(path/'metrics.csv')
            assert sha(path/'engine.log')==row['engine_log_sha256']
            assert row['seed']==seed and row['forced_passes']==2 and row['mode']=='split' and row['split']==[12,4] and row['steps']==16
            assert row['final']['width']==1920 and row['final']['height']==1080 and row['final']['avg_frame_rate']=='24/1'
            assert intent['source_sha256']==payload['inputs']
            assert {k:v for k,v in intent['asset_pins'].items()if k not in ('video.h3','video.v3')}==payload['other_assets']
            assert intent['asset_pins'][('video.h3','video.v3')[ii]]==proof['checkpoints'][ii]
            assert args[args.index('--checkpoint')+1]==row['model']
            for flag in ('--checkpoint','-o'):args[args.index(flag)+1]='*'
            assert args==payload['argv']
            outcomes.append(q['frame_count'])
    return outcomes

def test():
    require(__debug__,'需要正常模式')
    if not (ROOT/'archive/audit/current').is_dir() or not (PROJECT/'story.json').is_file():
        print('selftest 要用一支做完的项目和两组冻结的 A/B 记录（archive\\audit\\current），这个工作区里没有。请改跑 run_evals.py --deterministic-only --sandbox。')
        return 2
    lmv.check_db()
    assert lmv.DB['video']=={'standard':'video.h3'}
    assert lmv.DB['default']=='standard'
    assert not (ROOT/read(ROOT/'system/config/challenger.json')['path']).exists()
    for k in ('../outside',r'D:\else','a/b','a..','x%1','COM1','NUL','!bad','测试','temp x'):
        expect_stop(lmv.path_id,k)
    for k in ('GlassA','Test-v05','Video_1'):assert lmv.path_id(k).parent==lmv.JOBS
    s=read(PROJECT/'story.json')
    track=read(PROJECT/'song.json')
    duration=min(int(lmv.stream(lmv.checked(track['inputs'][k]),'audio')['duration_ts']) for k in ('vocals','master'))
    rows=compile_cuts(s,track,duration)
    assert sum(t['cut']for t in rows)==212 and sum(t['tail']for t in rows)==12
    expect_stop(compile_cuts,s,track,1300000)
    expect_stop(compile_cuts,dict(s,until_frame=698),track,2200000)
    for name,look in read(PROJECT/'looks.json').items():
        path=lmv.project_file(look['prompt'], PROJECT)
        assert path.read_text('utf8').strip().startswith(sheet.trigger().rstrip(', ')) and look['reference'].startswith('anchor.')
        assert asset(look['reference'],True).exists()
        assert look['width']%32==look['height']%32==0
    for q in ('hook','verse','irisA','irisB','irisC','irisD'):
        prompt=lmv.project_file(q, PROJECT).read_text('utf8')
        for section in ('subject_definitions','summary','retention_analysis','detailed_description','overall_soundscape','non_diegetic_music'):
            assert prompt.count(section+':')==1
        assert q in track['segments']
    env=lmv.environment(lmv.JOBS)
    assert env['TELA_OFFLINE']=='1' and env['HF_HUB_OFFLINE']=='1' and env['COMFYUI_MODELS']=='off'
    for name in ('tela','sd','ffmpeg','ffprobe'):assert asset(name,True).is_relative_to(ROOT/'system')
    paths=[ROOT/name/'skills/lmv-tela/SKILL.md'for name in ('.agents','.claude')]
    assert sha(paths[0])==sha(paths[1])
    for path in paths:
        assert (path.parent/'../../../system/skills/live-action-mv/SKILL.md').resolve(strict=True)==ROOT/'system/skills/live-action-mv/SKILL.md'
    matrix=recipe_grid()
    frames=review_archives()
    state=lmv.history(PROJECT)
    print(json.dumps(dict(offline=True,production=lmv.DB['default'],archive_pairs=2,frames=sum(frames),cut_frames=sum(x['cut']for x in rows),
        permutations=len(matrix),allowed=sum(matrix.values()),rejected=len(matrix)-sum(matrix.values()),handoff_revision=state[0],agents_share_core=True,
        note='Validation checks files and frozen records. It does not re-create or re-grade removed media.'),ensure_ascii=False,indent=2))
if __name__=='__main__':sys.exit(test())

