@echo off
setlocal
set "LMV_ROOT=%~dp0"
set "LMV_TMP=%LMV_ROOT%var\cache\tmp"
set "LMV_MPL=%LMV_ROOT%var\cache\mpl"
set "LMV_XDG=%LMV_ROOT%var\cache\xdg"
set "CUDA_CACHE_PATH=%LMV_ROOT%var\cache\cuda"
set "HF_HOME=%LMV_ROOT%var\cache\hf"
set "TORCH_HOME=%LMV_ROOT%var\cache\torch"
if not exist "%LMV_TMP%" mkdir "%LMV_TMP%"
if not exist "%LMV_MPL%" mkdir "%LMV_MPL%"
if not exist "%LMV_XDG%" mkdir "%LMV_XDG%"
if not exist "%CUDA_CACHE_PATH%" mkdir "%CUDA_CACHE_PATH%"
if not exist "%HF_HOME%" mkdir "%HF_HOME%"
if not exist "%TORCH_HOME%" mkdir "%TORCH_HOME%"
set "TEMP=%LMV_TMP%"
set "TMP=%LMV_TMP%"
set "TMPDIR=%LMV_TMP%"
set "MPLCONFIGDIR=%LMV_MPL%"
set "XDG_CACHE_HOME=%LMV_XDG%"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
if not exist "%LMV_ROOT%system\python312\python.exe" (
  echo NineGates: the runtime is not installed yet. Run install.cmd first ^(see INSTALL.md^).
  exit /b 2
)
"%LMV_ROOT%system\python312\python.exe" -I -B -X utf8 "%LMV_ROOT%system\tools\lmv.py" %*
exit /b %errorlevel%
