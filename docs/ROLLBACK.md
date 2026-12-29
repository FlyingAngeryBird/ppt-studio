# 版本回退与历史归档

## 检查 v0.3 Git 基线

`v0.3-baseline` 记录阶段 1 的源码和文档。先用 `git status` 确认当前改动，再把标签导出到新的隔离目录检查。Git 基线之外的 SQLite 和 WAL、任务快照、上传、作品及本地模板，应在服务停止或使用一致快照时单独备份。回退代码时应按版本的存储格式和路径验证数据副本。

## 试运行历史 v0.2 副本

外层 `_archive/20261207-pre-clean/ppt-studio-rollback-20261203-164432/runnable/` 包含历史 v0.2 源码及当时的任务、上传和作品。归档内的 `cutover.py` 按原位置硬编码了目录和 7900 端口，调用可能先停止当前服务，再因归档路径变化而无法替换文件。它仅供追溯原切换步骤。

从当前项目根执行下列命令。独立副本使用已安装的 Python 和 Harness 启动器，数据、端口及 Harness 配置目录均与现网分开。检查历史界面和已有数据时无需模型凭据。

```sh
repo=$(pwd -P)
snapshot="$repo/../_archive/20261207-pre-clean/ppt-studio-rollback-20261203-164432/runnable"
scratch=$(mktemp -d "${TMPDIR:-/tmp}/ppt-studio-v02.XXXXXX")
rsync -rpt --exclude='/engine' --exclude='/.git' --exclude='.venv' \
  --exclude='.env' --exclude='.env.*' --exclude='__pycache__' "$snapshot/" "$scratch/"
PPT_STUDIO_DSH="$repo/engine/dsh.sh" \
PPT_STUDIO_DSH_HOME="$scratch/.harness" \
PPT_STUDIO_JOBS_DIR="$scratch/studio/.jobs" \
PPT_STUDIO_INPUTS_DIR="$scratch/ppt-master/inputs" \
PPT_STUDIO_PROJECTS_DIR="$scratch/ppt-master/projects" \
PPT_STUDIO_TEMPLATES_DIR="$scratch/ppt-master/skills/ppt-master/templates" \
PYTHONDONTWRITEBYTECODE=1 "$repo/ppt-master/.venv/bin/python" "$scratch/studio/server.py" 17900
```

打开 `http://127.0.0.1:17900/`，确认 `/api/health` 显示 `0.2`，检查任务列表和历史作品后用 Ctrl-C 停止副本。正式切换版本前先制定部署方案并离线复核数据格式。历史 v0.2 使用任务 JSON，不能承接 v0.3 SQLite 中新增的任务和交付记录。
