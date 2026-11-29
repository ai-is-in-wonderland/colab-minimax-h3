# おまかせのセル・cut.json 版（auto_cell_json.py）（MiniMax H3・全カット自動・作り方をカットごとに選べる）AI is in Wonderland
# 使い方：ランタイムのタイプを G4（なければ A100）にして、下の SET を自分の素材の組の名前にし、▶ を1回押す → ドライブの許可だけ押す。
# カットのフォルダ（マイドライブ/AI_Colab/H3/inputs/<SET>/<カット>/）に入れる物で、作り方が決まる（cut.json があれば、そちらが優先）：
#   start.png ＋ voice.wav ＋ prompt.txt → 最初の絵から、口を声に合わせて作る（auto_cell.py と同じ）
#   start.png ＋ prompt.txt（声なし）   → 最初の絵から作る。音は H3 が作る
#   prompt.txt だけ                     → 文字だけから作る。音は H3 が作る
#   cut.json の例：{"mode": "ref", "images": ["a.png", "b.png"], "audio": "voice.wav", "seconds": 8, "steps": 4, "seed": 1}
#     mode："frame"（最初の絵から）／"ref"（参照の絵 最大4枚）／"text"（文字だけ）
#     images：絵のファイル名（frame は1枚目が最初の絵、ref は最大4枚）。last_frame：frame で最後の絵も決めたい時
#     audio：声の WAV（書かなければ voice.wav があれば使う。"audio": null で声を使わない＝H3 が音も作る）
#     seconds：長さ（声がある時は書かなければ声の長さ＋0.6秒。声が無い時は書かなければ 6 秒）
#     steps：4 か 8。seed：同じ数なら同じ結果。prompt：プロンプトのファイル名（ふつうは prompt.txt）
SET = 'sample'          # 素材の組（マイドライブ/AI_Colab/H3/inputs/<SET>/<カット>/ に start.png・voice.wav・prompt.txt）
MAX_MIN = 90            # これを過ぎたら、何をしていても止める（ユニットを守る）
STOP_AT_END = True      # 終わったらランタイムを止める
import os, re, json, time, shutil, subprocess, threading, urllib.request, urllib.error, uuid, glob
T0 = time.time()
from google.colab import drive, runtime
drive.mount('/content/drive')
BASE = '/content/drive/MyDrive/AI_Colab/H3'
IN = f'{BASE}/inputs/{SET}'
os.environ['TZ'] = 'Asia/Tokyo'; time.tzset()   # フォルダの名前を日本の時刻に
OUT = f"{BASE}/output/{time.strftime('%Y%m%d_%H%M')}_auto"
prev = sorted(glob.glob(f'{BASE}/output/*_auto/_STATUS.txt'))
if prev and '終わり' not in open(prev[-1], encoding='utf-8').read():
    OUT = os.path.dirname(prev[-1])          # 前の回が途中なら、同じフォルダで続きから
os.makedirs(OUT, exist_ok=True)
def status(msg):
    line = time.strftime('%H:%M:%S') + ' ' + msg
    print(line)
    open(f'{OUT}/_STATUS.txt', 'a', encoding='utf-8').write(line + '\n')
def stop(why):
    status('止める：' + why)
    if STOP_AT_END:
        time.sleep(3)
        runtime.unassign()
RUN_ID = T0
def watchdog(my=RUN_ID):
    while time.time() - T0 < MAX_MIN * 60:
        time.sleep(30)
        if globals().get('RUN_ID') != my:
            return
    stop(f'時間切れ（{MAX_MIN}分）')
threading.Thread(target=watchdog, daemon=True).start()
def sh(cmd, timeout=1800):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
try:
    # 1. GPU
    q = sh(['nvidia-smi', '--query-gpu=name,memory.total', '--format=csv,noheader'], 60).stdout.strip()
    if not q or int(re.sub(r'\D', '', q.split(',')[1]) or 0) < 70 * 1024:
        raise RuntimeError('GPU が足りない（' + (q or 'なし') + '）。ランタイムのタイプを G4 か A100 にして、もう一度')
    status('GPU：' + q)
    # 2. ComfyUI と PyTorch
    WHL = 'nvidia_cublas-13.1.1.3-py3-none-manylinux_2_27_x86_64.whl'
    if not os.path.exists('/content/ComfyUI/main.py'):
        sh(['git', 'clone', '-q', 'https://github.com/Comfy-Org/ComfyUI', '/content/ComfyUI'])
    sh(['pip', '-q', 'install', '-r', '/content/ComfyUI/requirements.txt'])
    for _ in range(10):
        sh(['curl', '-sL', '-C', '-', '--retry', '20', '--retry-all-errors', '-o', f'/tmp/{WHL}', 'https://pypi.nvidia.com/nvidia-cublas/' + WHL])
        if os.path.exists(f'/tmp/{WHL}') and os.path.getsize(f'/tmp/{WHL}') >= 420_000_000:
            break
    sh(['pip', 'install', '-q', f'/tmp/{WHL}'])
    sh(['pip', '-q', 'install', '--upgrade', 'torch', 'torchvision', 'torchaudio', '--index-url', 'https://download.pytorch.org/whl/cu130'])
    sh(['pip', '-q', 'install', 'huggingface_hub[hf_xet]'])
    if not re.search(r'Version:\s*13\.1', sh(['pip', 'show', 'nvidia-cublas']).stdout):
        sh(['pip', 'install', '-q', '--no-deps', '--force-reinstall', f'/tmp/{WHL}'])
    status('ComfyUI と PyTorch を入れた')
    # 3. モデル
    os.environ['HF_XET_HIGH_PERFORMANCE'] = '1'
    from huggingface_hub import hf_hub_download
    M = '/content/ComfyUI/models'
    FILES = [('diffusion_models', 'minimax_h3_fastvideo_vsa_datafree_1300step_4step_int8_convrot.safetensors', 'Kijai/MiniMax-H3-experimental', 'minimax_h3_fastvideo_vsa_datafree_1300step_4step_int8_convrot.safetensors', 22.9),
             ('vae', 'minimax_h3_video_vae_int8_convrot.safetensors', 'Kijai/MiniMax-H3-experimental', 'minimax_h3_video_vae_int8_convrot.safetensors', 3.17),
             ('text_encoders', 'qwen3vl_32b_minimax_h3_int8_convrot.safetensors', 'Comfy-Org/MiniMax-H3', 'text_encoders/qwen3vl_32b_minimax_h3_int8_convrot.safetensors', 27.14),
             ('vae', 'minimax_h3_audio_vae_fp32.safetensors', 'Comfy-Org/MiniMax-H3', 'vae/minimax_h3_audio_vae_fp32.safetensors', 0.61)]
    for sub, name, repo, path, want in FILES:
        dst = f'{M}/{sub}/{name}'
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        for _ in range(3):
            if os.path.exists(dst) and os.path.getsize(dst) / 1e9 > want * 0.95:
                break
            try:
                shutil.move(hf_hub_download(repo, path, local_dir='/content/hf_tmp'), dst)
            except Exception as e:
                status('モデルの取り直し：' + name + ' ' + str(e)[:80])
        if not (os.path.exists(dst) and os.path.getsize(dst) / 1e9 > want * 0.95):
            raise RuntimeError('モデルが入らない：' + name)
    status('モデル4本がそろった')
    # 4. 素材のフォルダ → 仕事の一覧（作り方はカットごと：cut.json か、入っているファイルで決める）
    import wave
    DEFAULT_SEC = 6.0
    def load_cut2(J):
        d = f'{IN}/{J}'
        cj = f'{d}/cut.json'
        cut = json.load(open(cj, encoding='utf-8')) if os.path.exists(cj) else {}
        imgs = cut.get('images') or (['start.png'] if os.path.exists(f'{d}/start.png') else [])
        if isinstance(imgs, str):
            imgs = [imgs]
        if 'audio' in cut:
            aud = cut['audio'] or None
        else:
            aud = 'voice.wav' if os.path.exists(f'{d}/voice.wav') else None
        mode = cut.get('mode') or ('frame' if imgs else 'text')
        if mode not in ('frame', 'ref', 'text'):
            raise ValueError("mode は 'frame'・'ref'・'text' のどれか")
        if mode == 'frame' and len(imgs) < 1:
            raise ValueError('frame には最初の絵（start.png か images）が要る')
        if mode == 'ref' and not 1 <= len(imgs) <= 4:
            raise ValueError('ref の絵は1〜4枚')
        if mode == 'text':
            imgs = []
        pf = cut.get('prompt', 'prompt.txt')
        last = cut.get('last_frame') if mode == 'frame' else None
        for f in imgs + ([aud] if aud else []) + [pf] + ([last] if last else []):
            if not os.path.exists(f'{d}/{f}'):
                raise ValueError(f'ファイルが無い：{f}')
        sec = cut.get('seconds')
        if not sec:
            if aud:
                try:
                    with wave.open(f'{d}/{aud}') as wf:
                        sec = round(wf.getnframes() / wf.getframerate() + 0.6, 3)
                except Exception as e:
                    raise ValueError(f'声のファイルが読めない（{aud}・WAV にするか、cut.json に seconds を書く）：{e}')
            else:
                sec = DEFAULT_SEC
        steps = int(cut.get('steps', 4))
        if steps not in (4, 8):
            raise ValueError('steps は 4 か 8')
        def put(f):
            shutil.copy(f'{d}/{f}', f'/content/ComfyUI/input/{J}_{f}')
            return f'{J}_{f}'
        return dict(id=J, mode=mode, imgs=[put(f) for f in imgs], last=put(last) if last else None, aud=put(aud) if aud else None,
                    prompt=open(f'{d}/{pf}', encoding='utf-8').read().strip(), frames=round(float(sec) * 24), steps=steps, seed=int(cut.get('seed', 1)))
    jobs = []
    for J in sorted(j for j in os.listdir(IN) if os.path.isdir(f'{IN}/{j}')):
        try:
            jobs.append(load_cut2(J))
            jj = jobs[-1]
            status(f"{J}：{dict(frame='最初の絵から', ref='参照の絵から', text='文字だけから')[jj['mode']]}・" + ('声に口を合わせる' if jj['aud'] else '音は H3 が作る') + f"・{jj['frames'] / 24:.1f}秒")
        except Exception as e:
            status(f'{J}：素材がそろっていない → 飛ばす（{e}）')
    if not jobs:
        raise RuntimeError(f'カットが無い：{IN} に、カットごとのフォルダ（prompt.txt と、必要なら start.png・voice.wav・cut.json）を入れる')
    status(f'カット {len(jobs)} 本：' + ', '.join(j['id'] for j in jobs))
    # 5. ComfyUI を画面なしで起動
    HOST = 'http://127.0.0.1:8188'
    proc = subprocess.Popen(['python', 'main.py', '--listen', '127.0.0.1', '--port', '8188'], cwd='/content/ComfyUI', stdout=open('/content/comfy.log', 'w'), stderr=subprocess.STDOUT)
    for _ in range(240):
        time.sleep(2)
        try:
            urllib.request.urlopen(HOST + '/system_stats', timeout=5)
            break
        except Exception:
            pass
    else:
        raise RuntimeError('ComfyUI が起動しない（/content/comfy.log）')
    get = lambda p, t=30: json.load(urllib.request.urlopen(HOST + p, timeout=t))
    def post(p, body, t=60):
        return urllib.request.urlopen(urllib.request.Request(HOST + p, data=json.dumps(body).encode(), headers={'Content-Type': 'application/json'}), timeout=t)
    info = get('/object_info', 120)
    def fill(cls, want):   # この ComfyUI にある入力だけ・足りない入力は既定の値
        i = info.get(cls, {}).get('input', {})
        spec = {**i.get('required', {}), **i.get('optional', {})}
        use = {k: v for k, v in want.items() if k in spec or isinstance(v, list) or '.' in k}
        for k, s in spec.items():
            if k in use or not isinstance(s[0], (str, list)):
                continue
            if isinstance(s[0], str) and s[0] not in ('INT', 'FLOAT', 'STRING', 'BOOLEAN', 'COMBO'):
                continue
            if len(s) > 1 and isinstance(s[1], dict) and 'default' in s[1]:
                use[k] = s[1]['default']
            elif isinstance(s[0], list) and s[0]:
                use[k] = s[0][0]
        return use
    def build(j):
        g = {}
        def add(nid, ct, inputs):
            g[nid] = {'class_type': ct, 'inputs': fill(ct, inputs)}
            return [nid, 0]
        m = add('1', 'UNETLoader', {'unet_name': FILES[0][1], 'weight_dtype': 'default'})
        m = add('2', 'MiniMaxH3SigmaShift', {'model': m, 'shift_video': 12.0, 'shift_audio': 3.0})
        m = add('3', 'ModelAttentionBackend', {'model': m, 'attention': 'comfy kitchen attention'})
        m = add('4', 'BlockSparseAttention', {'model': m, 'selection': 'vsa', 'selection.keep_percent': 10.0, 'start_percent': 0.2, 'end_percent': 1.0,
                                             'dense_blocks': '', 'min_tokens': 12288, 'extra_tokens': 256, 'sink_conditioning': 'exact_kv_and_rows', 'verbose': False})
        add('10', 'CLIPLoader', {'clip_name': FILES[2][1], 'type': 'minimax', 'device': 'default'})
        add('12', 'VAELoader', {'vae_name': FILES[1][1]})
        add('14', 'VAELoader', {'vae_name': FILES[3][1]})
        W, H = 1536, 864
        if j['mode'] == 'ref':
            refs = {}
            for k, f in enumerate(j['imgs']):
                add(str(60 + k), 'LoadImage', {'image': f})
                refs[f'ref_images.ref_image_{k}'] = [str(60 + k), 0]
            if j['aud']:
                add('38', 'LoadAudio', {'audio': j['aud']})
                refs['ref_audios.ref_audio_0'] = ['38', 0]
            add('20', 'MiniMaxH3ReferenceToVideo', {'clip': ['10', 0], 'vae': ['12', 0], 'audio_vae': ['14', 0], **refs,
                                                    'prompt': j['prompt'], 'width': W, 'height': H, 'length': j['frames']})
        else:
            inp = {'clip': ['10', 0], 'vae': ['12', 0], 'prompt': j['prompt'], 'width': W, 'height': H, 'length': j['frames']}
            if j['mode'] == 'frame':
                add('16', 'LoadImage', {'image': j['imgs'][0]})
                add('17', 'ImageScale', {'image': ['16', 0], 'upscale_method': 'lanczos', 'width': W, 'height': H, 'crop': 'center'})
                inp['first_frame'] = ['17', 0]
                if j['last']:
                    add('18', 'LoadImage', {'image': j['last']})
                    add('19', 'ImageScale', {'image': ['18', 0], 'upscale_method': 'lanczos', 'width': W, 'height': H, 'crop': 'center'})
                    inp['last_frame'] = ['19', 0]
            add('20', 'MiniMaxH3ImageToVideo', inp)
        if j['aud']:   # 声を固定して、口を合わせる（音声のノイズマスク 0）
            if '38' not in g:
                add('38', 'LoadAudio', {'audio': j['aud']})
            add('39', 'VAEEncodeAudio', {'audio': ['38', 0], 'vae': ['14', 0]})
            add('40', 'SolidMask', {'value': 0.0, 'width': 32, 'height': 32})
            add('41', 'SetLatentNoiseMask', {'samples': ['39', 0], 'mask': ['40', 0]})
            add('42', 'LTXVConcatAVLatent', {'video_latent': ['20', 1], 'audio_latent': ['41', 0]})
            latent = ['42', 0]
        else:          # 声なし：H3 が音も作る
            latent = ['20', 1]
        add('45', 'RandomNoise', {'noise_seed': j['seed']})
        add('46', 'KSamplerSelect', {'sampler_name': 'er_sde'})
        add('47', 'BasicScheduler', {'model': m, 'scheduler': 'simple', 'steps': j['steps'], 'denoise': 1.0})
        add('48', 'BasicGuider', {'model': m, 'conditioning': ['20', 0]})
        add('49', 'SamplerCustomAdvanced', {'noise': ['45', 0], 'guider': ['48', 0], 'sampler': ['46', 0], 'sigmas': ['47', 0], 'latent_image': latent})
        add('50', 'VAEDecode', {'samples': ['49', 0], 'vae': ['12', 0]})
        if j['aud']:
            sound = ['38', 0]
        else:
            add('51', 'VAEDecodeAudio', {'samples': ['49', 0], 'vae': ['14', 0]})
            sound = ['51', 0]
        add('53', 'CreateVideo', {'images': ['50', 0], 'audio': sound, 'fps': 24.0})
        add('54', 'SaveVideo', {'video': ['53', 0], 'filename_prefix': 'H3auto/' + j['id'], 'format': 'auto', 'codec': 'auto'})
        return g
    # 6. 1本ずつ作って、できたらすぐドライブへ
    for n, j in enumerate(jobs, 1):
        if os.path.exists(f"{OUT}/{j['id']}.mp4"):
            status(f"[{n}/{len(jobs)}] {j['id']}：もうできている → 飛ばす"); continue
        t = time.time()
        try:
            pid = json.load(post('/prompt', {'prompt': build(j), 'client_id': str(uuid.uuid4())}))['prompt_id']
        except urllib.error.HTTPError as e:
            status(f"[{n}/{len(jobs)}] {j['id']}：断られた " + e.read().decode('utf-8', 'replace')[:300]); continue
        out, err, silent = {}, None, 0
        while True:
            time.sleep(3)
            try:
                h = get('/history/' + pid); silent = 0
            except Exception:
                h = {}; silent += 1
                if silent > 20:
                    err = 'ComfyUI が返事をしない'; break
            if pid in h:
                s = h[pid].get('status', {})
                if s.get('status_str') == 'error':
                    err = json.dumps(s.get('messages', []), ensure_ascii=False)[-400:]
                out = h[pid].get('outputs', {}); break
            if time.time() - t > 900:
                err = '15分たっても終わらない'
                post('/interrupt', {}); post('/queue', {'clear': True}); break
        files = [f for nd in out.values() for k in ('video', 'images', 'gifs') for f in (nd.get(k) or [])]
        if files:
            f = files[0]
            shutil.copy(os.path.join('/content/ComfyUI/output', f.get('subfolder') or '', f['filename']), f"{OUT}/{j['id']}.mp4")
        json.dump({'id': j['id'], 'seconds': round(time.time() - t, 1), 'frames': j['frames'], 'error': err}, open(f"{OUT}/{j['id']}.json", 'w'), ensure_ascii=False)
        status(f"[{n}/{len(jobs)}] {j['id']}：" + (f'NG {err}' if err or not files else f'{round(time.time() - t)}秒 → ドライブへ保存'))
        if err == 'ComfyUI が返事をしない':
            break
    status(f'終わり（{round((time.time() - T0) / 60)}分）。動画は ' + OUT.replace('/content/drive/MyDrive/', 'マイドライブ/'))
    stop('全部終わった')
except Exception as e:
    status('NG：' + str(e)[:300])
    stop('止まったので、ユニットを守るために止める（もう一度押せば続きから）')
