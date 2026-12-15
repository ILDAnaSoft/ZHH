#!/usr/bin/env bash
# Helper script for cutflow ROOT -> HDF5 feature conversion 
#
# Converts the features of several cutflow steering files to HDF5 items on HTCondor in one
# AnalysisCombine workflow (see workflows/analysis/AnalysisCombine.py):
#   1. scripts/combine_steering_features.py merges their features/interpret and sources sections
#      into $OUT_DIR/$NAME.yaml (no actions; per-source feature lists, missing branches dropped)
#   2. law run AnalysisCombine --steer $OUT_DIR/$NAME.yaml --workdir $OUT_DIR
# The throwaway $OUT_DIR/combined.<source>.h5 files are only used for planning; the cutflow runs
# of the single channels link the converted items into their own .h5 files.
#
# usage: schedule_feature_conversion.sh [law arguments, e.g. --print-status 0 or --parallel-jobs 500]
# env:   STEERING_FILES  steering files to merge, as one string separated by spaces, e.g.
#                        "config/eeHHbbbb.yaml config/mmHHbbbb.yaml" (default: the ee, mm, vv and qq files in config/)
#        OUT_DIR         where the merged file and planning .h5 files go (default: $DATA_PATH/AnalysisCombine/_combined)
#        NAME            stem of the merged file, also names the plan directory (default: HHbbbb_features)
#        SKIP_COMBINE=1  reuse an existing $OUT_DIR/$NAME.yaml
#        EXCLUDE_SOURCES sources not to convert, e.g. "qqhh" while its production is still running
#
# Changing the merged features or sources gives a new plan_id, i.e. a new plan and job file.
# Per default, this converts the features of all config files of the ZHH analysis.

set -e

REPO_ROOT="$( cd "$( dirname "$( realpath "${BASH_SOURCE[0]}" )" )/.." && pwd )"
cd "$REPO_ROOT"
source workflows/setup.sh >/dev/null 2>&1

STEERING_FILES=${STEERING_FILES:-"config/eeHHbbbb.yaml config/mmHHbbbb.yaml config/vvHHbbbb.yaml config/qqHHbbbb.yaml"}
OUT_DIR=${OUT_DIR:-$DATA_PATH/AnalysisCombine/_combined}
NAME=${NAME:-HHbbbb_features}
STEER="$OUT_DIR/$NAME.yaml"

mkdir -p "$OUT_DIR"

if [[ "${SKIP_COMBINE:-0}" != "1" ]]; then
    python3 scripts/combine_steering_features.py -o "$STEER" $STEERING_FILES ${EXCLUDE_SOURCES:+--exclude-sources $EXCLUDE_SOURCES}
fi

cd "$REPO_ROOT/workflows"
exec law run AnalysisCombine --steer "$STEER" --workdir "$OUT_DIR" --poll-interval=60sec --workers 1 "$@"
