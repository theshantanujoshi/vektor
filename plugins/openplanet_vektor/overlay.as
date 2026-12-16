// vektor M2-C Live In-Game Coaching HUD & Async IPC Brief Loader
// Owns real-time HUD presentation only; hypothesis verification stays in vektor.

[Setting category="Overlay HUD" name="Enable Live Coaching HUD"]
bool S_OverlayEnabled = true;

[Setting category="Overlay HUD" name="Backend API URL"]
string S_OverlayApiUrl = "http://127.0.0.1:8420";

[Setting category="Overlay HUD" name="Auto-hide Outside Active Session"]
bool S_OverlayAutoHide = true;

[Setting category="Overlay HUD" name="Show Lateral Line Bar"]
bool S_OverlayShowLineBar = true;

[Setting category="Overlay HUD" name="HUD Background Alpha" min=0.25 max=1.0]
float S_OverlayAlpha = 0.97f;

// Small, bundled cover crop keeps GPU texture memory below half a megabyte.
UI::Texture@ g_overlayBackground = UI::LoadTexture("assets/hud-background.png");

class VektorTrackPoint {
    float sM;
    float x;
    float y;
    float z;
    float nx;
    float nz;
    float corridorHalfWidthM;
    float refTMs;
    float refSpeedKmh;
    float refLatOffsetM;
}

class VektorSegmentInfo {
    string segmentId;
    float sStartM;
    float sEndM;
}

class VektorPredicate {
    string metricKey;
    string op;
    float targetLow;
    float targetHigh;
    bool hasTargetHigh;
    float baselineValue;
    string unit;
    bool liveSupported;

    bool IsSatisfied(float value) {
        if (op == "le") return value <= targetLow;
        if (op == "ge") return value >= targetLow;
        if (op == "between") {
            float upper = hasTargetHigh ? targetHigh : targetLow;
            return value >= targetLow && value <= upper;
        }
        if (op == "delta_le") return (value - baselineValue) <= targetLow;
        return false;
    }
}

class VektorCue {
    string hypothesisId;
    int priority;
    string segmentId;
    float sStartM;
    float sEndM;
    float onsetSM;
    float cueStartM;
    string shortDrill;
    float expectedGainLow;
    float expectedGainHigh;
    array<VektorPredicate@> predicates;

    // Mutable per-lap runtime accumulators (reset cleanly per lap or respawn).
    bool entered;
    bool completed;
    int sampleCount;
    int firstTMs;
    int lastTMs;
    float entrySpeedKmh;
    float exitSpeedKmh;
    float minSpeedKmh;
    float apexAbsLatM;
    float stationLatSum;
    int stationLatCount;
    int lastStationIdx;
    float totalDtMs;
    float brakeOverlapDtMs;
    float throttleDtMs;
    int prevNzSteerSign;
    int steerReversals;

    VektorCue() {
        ResetRuntime();
    }

    void ResetRuntime() {
        entered = false;
        completed = false;
        sampleCount = 0;
        firstTMs = -1;
        lastTMs = -1;
        entrySpeedKmh = 0.0f;
        exitSpeedKmh = 0.0f;
        minSpeedKmh = 1e9f;
        apexAbsLatM = 0.0f;
        stationLatSum = 0.0f;
        stationLatCount = 0;
        lastStationIdx = -1;
        totalDtMs = 0.0f;
        brakeOverlapDtMs = 0.0f;
        throttleDtMs = 0.0f;
        prevNzSteerSign = 0;
        steerReversals = 0;
    }

    void RecordSample(
        int tMs,
        int stationIdx,
        float speedKmh,
        float latVsLineM,
        float steer,
        float throttle,
        float brake
    ) {
        if (!entered) {
            entered = true;
            firstTMs = tMs;
            entrySpeedKmh = speedKmh;
        }

        float dtMs = 1000.0f / 60.0f;
        if (lastTMs >= 0) {
            float rawDt = float(tMs - lastTMs);
            dtMs = Math::Clamp(rawDt, 0.0f, 250.0f);
        }
        lastTMs = tMs;
        sampleCount += 1;
        exitSpeedKmh = speedKmh;

        float absLat = Math::Abs(latVsLineM);
        if (stationIdx != lastStationIdx) {
            stationLatSum += absLat;
            stationLatCount += 1;
            lastStationIdx = stationIdx;
        }
        if (speedKmh < minSpeedKmh) {
            minSpeedKmh = speedKmh;
            apexAbsLatM = absLat;
        }

        totalDtMs += dtMs;
        if (brake > 0.1f && Math::Abs(steer) > 0.25f) {
            brakeOverlapDtMs += dtMs;
        }
        if (throttle > 0.85f) {
            throttleDtMs += dtMs;
        }
        if (Math::Abs(steer) > 0.1f) {
            int sign = steer > 0.0f ? 1 : -1;
            if (prevNzSteerSign != 0 && sign != prevNzSteerSign) {
                steerReversals += 1;
            }
            prevNzSteerSign = sign;
        }
    }

    float MetricValue(const string &in metricKey) {
        if (metricKey == "brake_overlap_ms") return brakeOverlapDtMs;
        if (metricKey == "exit_speed_kmh") return exitSpeedKmh;
        if (metricKey == "entry_speed_kmh") return entrySpeedKmh;
        if (metricKey == "min_speed_kmh") return sampleCount > 0 ? minSpeedKmh : 0.0f;
        if (metricKey == "apex_abs_lateral_offset_m") return apexAbsLatM;
        if (metricKey == "mean_abs_lateral_offset_m") {
            return stationLatCount > 0 ? (stationLatSum / float(stationLatCount)) : 0.0f;
        }
        if (metricKey == "throttle_ratio") {
            return throttleDtMs / Math::Max(1.0f, totalDtMs);
        }
        if (metricKey == "steer_reversal_rate") {
            float elapsedMs = (firstTMs >= 0 && lastTMs >= firstTMs)
                ? float(lastTMs - firstTMs)
                : totalDtMs;
            return float(steerReversals) / Math::Max(0.1f, elapsedMs / 1000.0f);
        }
        return 0.0f;
    }
}

class VektorOverlayBrief {
    string briefVersion;
    string mapUid;
    string mapName;
    string ruleset;
    string matchedLineId;
    float refTotalTimeMs;
    float lookaheadM = 120.0f;
    float flashDurationS = 2.5f;
    float respawnDeviationM = 25.0f;
    float dsM = 2.0f;
    array<VektorTrackPoint@> points;
    array<VektorSegmentInfo@> segments;
    array<VektorCue@> cues;
}

VektorOverlayBrief@ g_brief = null;
string g_briefMapUid = "";
string g_briefSource = "none";
string g_briefStatus = "idle";
bool g_fetchInFlight = false;
bool g_refreshQueued = false;
string g_queuedMapUid = "";
bool g_isDrivingActive = false;
int64 g_finishCooldownStartMs = -1;
bool g_finishRefreshDone = false;

int g_hudMode = 0; // 0=idle, 1=prestart, 2=racing, 3=finished
int g_lastRaceTimeMs = -99999;
int g_kPrev = 0;
float g_maxSM = 0.0f;
float g_curSM = 0.0f;
float g_curSpeedKmh = 0.0f;
bool g_hasDelta = false;
float g_curDeltaMs = 0.0f;
float g_curDeltaSpeedKmh = 0.0f;
float g_curLatOffsetM = 0.0f;
string g_curSegmentId = "";
int g_respawnResets = 0;

string g_flashVerdict = "";
string g_flashHeadline = "";
string g_flashDetail = "";
int64 g_flashExpiresWallMs = 0;

string BriefCachePath(const string &in mapUid) {
    return IO::FromStorageFolder("briefs") + "/" + mapUid + ".json";
}

bool ParseBriefJson(const string &in raw, const string &in sourceTag) {
    Json::Value doc = Json::Parse(raw);
    if (doc.GetType() != Json::Type::Object) return false;
    if (!doc.HasKey("track_points") || doc["track_points"].GetType() != Json::Type::Array) {
        return false;
    }
    Json::Value ptsArr = doc["track_points"];
    if (ptsArr.Length < 2) return false;

    VektorOverlayBrief@ b = VektorOverlayBrief();
    b.briefVersion = doc.HasKey("brief_version") ? string(doc["brief_version"]) : "";
    b.mapUid = doc.HasKey("map_uid") ? string(doc["map_uid"]) : "";
    b.mapName = (doc.HasKey("map_name") && doc["map_name"].GetType() == Json::Type::String)
        ? string(doc["map_name"])
        : b.mapUid;
    b.ruleset = doc.HasKey("ruleset") ? string(doc["ruleset"]) : "standard_no_tas";
    b.matchedLineId = doc.HasKey("matched_line_id") ? string(doc["matched_line_id"]) : "line_01";
    b.refTotalTimeMs = doc.HasKey("ref_total_time_ms") ? float(doc["ref_total_time_ms"]) : 0.0f;
    b.lookaheadM = doc.HasKey("lookahead_m") ? float(doc["lookahead_m"]) : 120.0f;
    b.flashDurationS = doc.HasKey("flash_duration_s") ? float(doc["flash_duration_s"]) : 2.5f;
    b.respawnDeviationM = doc.HasKey("respawn_deviation_m") ? float(doc["respawn_deviation_m"]) : 25.0f;

    for (uint i = 0; i < ptsArr.Length; i++) {
        Json::Value p = ptsArr[i];
        VektorTrackPoint@ tp = VektorTrackPoint();
        tp.sM = float(p["s_m"]);
        tp.x = float(p["x"]);
        tp.y = float(p["y"]);
        tp.z = float(p["z"]);
        tp.nx = float(p["nx"]);
        tp.nz = float(p["nz"]);
        tp.corridorHalfWidthM = float(p["corridor_half_width_m"]);
        tp.refTMs = float(p["ref_t_ms"]);
        tp.refSpeedKmh = float(p["ref_speed_kmh"]);
        tp.refLatOffsetM = float(p["ref_lateral_offset_m"]);
        b.points.InsertLast(tp);
    }
    if (b.points.Length >= 2) {
        b.dsM = Math::Max(0.25f, b.points[1].sM - b.points[0].sM);
    }

    if (doc.HasKey("segments") && doc["segments"].GetType() == Json::Type::Array) {
        Json::Value segArr = doc["segments"];
        for (uint i = 0; i < segArr.Length; i++) {
            Json::Value s = segArr[i];
            VektorSegmentInfo@ seg = VektorSegmentInfo();
            seg.segmentId = string(s["segment_id"]);
            seg.sStartM = float(s["s_start_m"]);
            seg.sEndM = float(s["s_end_m"]);
            b.segments.InsertLast(seg);
        }
    }

    if (doc.HasKey("cues") && doc["cues"].GetType() == Json::Type::Array) {
        Json::Value cueArr = doc["cues"];
        for (uint i = 0; i < cueArr.Length; i++) {
            Json::Value c = cueArr[i];
            VektorCue@ cue = VektorCue();
            cue.hypothesisId = string(c["hypothesis_id"]);
            cue.priority = int(c["priority"]);
            cue.segmentId = string(c["segment_id"]);
            cue.sStartM = float(c["s_start_m"]);
            cue.sEndM = float(c["s_end_m"]);
            cue.onsetSM = float(c["onset_s_m"]);
            cue.cueStartM = float(c["cue_start_m"]);
            cue.shortDrill = string(c["short_drill"]);
            cue.expectedGainLow = float(c["expected_gain_ms_low"]);
            cue.expectedGainHigh = float(c["expected_gain_ms_high"]);

            if (c.HasKey("predicates") && c["predicates"].GetType() == Json::Type::Array) {
                Json::Value predArr = c["predicates"];
                for (uint j = 0; j < predArr.Length; j++) {
                    Json::Value pr = predArr[j];
                    VektorPredicate@ pred = VektorPredicate();
                    pred.metricKey = string(pr["metric_key"]);
                    pred.op = string(pr["operator"]);
                    pred.targetLow = float(pr["target_low"]);
                    pred.hasTargetHigh = (
                        pr.HasKey("target_high") && pr["target_high"].GetType() != Json::Type::Null
                    );
                    pred.targetHigh = pred.hasTargetHigh ? float(pr["target_high"]) : 0.0f;
                    pred.baselineValue = float(pr["baseline_value"]);
                    pred.unit = string(pr["unit"]);
                    pred.liveSupported = bool(pr["live_supported"]);
                    cue.predicates.InsertLast(pred);
                }
            }
            b.cues.InsertLast(cue);
        }
    }

    @g_brief = b;
    g_briefMapUid = b.mapUid;
    g_briefSource = sourceTag;
    g_briefStatus = "ready (" + sourceTag + ")";
    return true;
}

bool LoadCachedBriefFromDisk(const string &in mapUid) {
    string path = BriefCachePath(mapUid);
    if (!IO::FileExists(path)) return false;
    IO::File@ f = IO::File(path, IO::FileMode::Read);
    string content = f.ReadToEnd();
    f.Close();
    return ParseBriefJson(content, "cache");
}

void SaveCachedBriefToDisk(const string &in mapUid, const string &in rawJson) {
    string folder = IO::FromStorageFolder("briefs");
    if (!IO::FolderExists(folder)) {
        IO::CreateFolder(folder, true);
    }
    IO::File@ f = IO::File(BriefCachePath(mapUid), IO::FileMode::Write);
    f.Write(rawJson);
    f.Flush();
    f.Close();
}

void CoroFetchBrief() {
    g_fetchInFlight = true;
    string targetUid = g_queuedMapUid;
    g_refreshQueued = false;
    if (targetUid == "" || g_isDrivingActive) {
        g_fetchInFlight = false;
        return;
    }

    string url = S_OverlayApiUrl + "/api/overlay/brief?map_uid="
        + Net::UrlEncode(targetUid)
        + "&ruleset=standard_no_tas";
    g_briefStatus = "fetching";
    Net::HttpRequest@ req = Net::HttpGet(url);
    while (!req.Finished()) {
        yield();
    }

    int code = req.ResponseCode();
    if (code == 200) {
        string body = req.String();
        if (ParseBriefJson(body, "live")) {
            SaveCachedBriefToDisk(targetUid, body);
        } else {
            g_briefStatus = "parse_error";
        }
    } else if (code == 404 || code == 409) {
        g_briefStatus = (g_brief !is null) ? "cached (no new ref)" : "no_reference";
    } else {
        g_briefStatus = (g_brief !is null) ? "offline_cache" : "backend_offline";
    }
    g_fetchInFlight = false;
}

void ScheduleBriefFetch(const string &in mapUid, bool allowWhileCached) {
    if (mapUid == "") return;
    if (g_briefMapUid != mapUid) {
        @g_brief = null;
        g_briefSource = "none";
        LoadCachedBriefFromDisk(mapUid);
        g_briefMapUid = mapUid;
    } else if (!allowWhileCached && g_brief !is null) {
        return;
    }

    if (g_isDrivingActive) {
        g_queuedMapUid = mapUid;
        g_refreshQueued = true;
        return;
    }
    if (!g_fetchInFlight) {
        g_queuedMapUid = mapUid;
        startnew(CoroFetchBrief);
    }
}

void OverlayResetRunState() {
    g_kPrev = 0;
    g_maxSM = 0.0f;
    g_curSM = 0.0f;
    g_lastRaceTimeMs = -99999;
    g_hasDelta = false;
    g_curDeltaMs = 0.0f;
    g_curDeltaSpeedKmh = 0.0f;
    g_curLatOffsetM = 0.0f;
    g_curSegmentId = "";
    g_respawnResets = 0;
    g_flashVerdict = "";
    g_flashHeadline = "";
    g_flashDetail = "";
    g_flashExpiresWallMs = 0;
    if (g_brief !is null) {
        for (uint i = 0; i < g_brief.cues.Length; i++) {
            g_brief.cues[i].ResetRuntime();
        }
    }
}

string FormatOverlayMetric(float value, const string &in unit) {
    if (unit == "ratio") return Text::Format("%.0f%%", value * 100.0f);
    if (unit == "ms" || unit == "km/h") return Text::Format("%.1f ", value) + unit;
    return Text::Format("%.2f ", value) + unit;
}

void TriggerFlashForCue(VektorCue@ cue) {
    int flashMs = (g_brief !is null) ? int(g_brief.flashDurationS * 1000.0f) : 2500;
    g_flashExpiresWallMs = Time::Now + flashMs;

    bool allSupported = true;
    for (uint i = 0; i < cue.predicates.Length; i++) {
        if (!cue.predicates[i].liveSupported) {
            allSupported = false;
            break;
        }
    }
    if (cue.sampleCount < 2 || !allSupported || cue.predicates.Length == 0) {
        g_flashVerdict = "info";
        g_flashHeadline = cue.segmentId + ": crossed";
        g_flashDetail = "Verify in vektor for statistical outcome";
        return;
    }

    int passedCount = 0;
    VektorPredicate@ firstFail = null;
    float firstFailVal = 0.0f;
    for (uint i = 0; i < cue.predicates.Length; i++) {
        VektorPredicate@ p = cue.predicates[i];
        float measured = cue.MetricValue(p.metricKey);
        if (p.IsSatisfied(measured)) {
            passedCount += 1;
        } else if (firstFail is null) {
            @firstFail = p;
            firstFailVal = measured;
        }
    }

    VektorPredicate@ primary = cue.predicates[0];
    float primaryVal = cue.MetricValue(primary.metricKey);
    int total = int(cue.predicates.Length);
    if (firstFail is null) {
        g_flashVerdict = "passed";
        g_flashHeadline = cue.segmentId + ": Target hit (" + tostring(passedCount) + "/" + tostring(total) + ")";
        g_flashDetail = primary.metricKey + " " + FormatOverlayMetric(primaryVal, primary.unit);
    } else {
        g_flashVerdict = "missed";
        g_flashHeadline = cue.segmentId + ": Target missed (" + tostring(passedCount) + "/" + tostring(total) + ")";
        g_flashDetail = firstFail.metricKey + " " + FormatOverlayMetric(firstFailVal, firstFail.unit)
            + " vs " + FormatOverlayMetric(firstFail.targetLow, firstFail.unit);
    }
}

void OverlayStep60Hz(CSceneVehicleVisState@ vis, int raceTimeMs) {
    if (!S_OverlayEnabled || vis is null) return;
    g_curSpeedKmh = vis.WorldVel.Length() * 3.6f;
    // Basic recording instruments must work before the first reference exists.
    if (g_brief is null || g_brief.points.Length < 2) {
        int nextMode = raceTimeMs < 0 ? 1 : 2;
        if (g_hudMode != nextMode || raceTimeMs < g_lastRaceTimeMs) OverlayResetRunState();
        g_hudMode = nextMode;
        g_isDrivingActive = raceTimeMs >= 0;
        g_lastRaceTimeMs = raceTimeMs;
        g_hasDelta = false;
        return;
    }

    if (raceTimeMs < 0) {
        if (g_hudMode != 1) {
            OverlayResetRunState();
        }
        g_hudMode = 1;
        g_isDrivingActive = false;
        g_lastRaceTimeMs = raceTimeMs;
        g_curSegmentId = g_brief.segments.Length > 0 ? g_brief.segments[0].segmentId : "";
        return;
    }

    if (g_hudMode != 2 || raceTimeMs < g_lastRaceTimeMs) {
        OverlayResetRunState();
    }
    g_hudMode = 2;
    g_isDrivingActive = true;
    g_finishCooldownStartMs = -1;
    g_finishRefreshDone = false;

    int nGrid = int(g_brief.points.Length);
    float speedMs = vis.WorldVel.Length();
    float dtS = g_lastRaceTimeMs >= 0
        ? Math::Max(0.016f, float(raceTimeMs - g_lastRaceTimeMs) / 1000.0f)
        : 0.016f;
    g_lastRaceTimeMs = raceTimeMs;

    int lo = 0;
    int hi = Math::Min(nGrid, 30);
    if (g_kPrev > 0) {
        int step = Math::Max(12, int(speedMs * dtS * 2.5f / g_brief.dsM) + 5);
        lo = Math::Max(0, g_kPrev - 2);
        hi = Math::Min(nGrid, g_kPrev + step);
    }

    vec3 pPos = vis.Position;
    int bestK = lo;
    float bestDist = 1e12f;
    for (int i = lo; i < hi; i++) {
        VektorTrackPoint@ pt = g_brief.points[i];
        float dx = pt.x - pPos.x;
        float dy = pt.y - pPos.y;
        float dz = pt.z - pPos.z;
        float d = Math::Sqrt(dx * dx + dy * dy + dz * dz);
        if (d < bestDist) {
            bestDist = d;
            bestK = i;
        }
    }

    bool respawned = false;
    if (bestDist > g_brief.respawnDeviationM) {
        int fullK = 0;
        float fullBest = 1e12f;
        for (int i = 0; i < nGrid; i++) {
            VektorTrackPoint@ pt = g_brief.points[i];
            float dx = pt.x - pPos.x;
            float dy = pt.y - pPos.y;
            float dz = pt.z - pPos.z;
            float d = Math::Sqrt(dx * dx + dy * dy + dz * dz);
            if (d < fullBest) {
                fullBest = d;
                fullK = i;
            }
        }
        if (fullBest < bestDist) {
            bestK = fullK;
            respawned = true;
        }
    }

    g_kPrev = bestK;
    VektorTrackPoint@ pk = g_brief.points[bestK];
    float u = 0.0f;
    float sEst = pk.sM;
    if (bestK < nGrid - 1) {
        VektorTrackPoint@ pk1 = g_brief.points[bestK + 1];
        float sx = pk1.x - pk.x;
        float sy = pk1.y - pk.y;
        float sz = pk1.z - pk.z;
        float len2 = sx * sx + sy * sy + sz * sz;
        if (len2 > 1e-6f) {
            float dotVal = (pPos.x - pk.x) * sx + (pPos.y - pk.y) * sy + (pPos.z - pk.z) * sz;
            u = Math::Clamp(dotVal / len2, 0.0f, 1.0f);
            sEst = pk.sM + u * (pk1.sM - pk.sM);
        }
    }

    if (respawned) {
        g_maxSM = sEst;
        g_respawnResets += 1;
        for (uint i = 0; i < g_brief.cues.Length; i++) {
            if (sEst <= g_brief.cues[i].sEndM) {
                g_brief.cues[i].ResetRuntime();
            }
        }
    } else {
        if (sEst < g_maxSM) sEst = g_maxSM;
        else g_maxSM = sEst;
    }
    g_curSM = sEst;

    float refT = pk.refTMs;
    float refSpd = pk.refSpeedKmh;
    float refLat = pk.refLatOffsetM;
    float trackLat = (pPos.x - pk.x) * pk.nx + (pPos.z - pk.z) * pk.nz;
    if (bestK < nGrid - 1) {
        VektorTrackPoint@ pk1 = g_brief.points[bestK + 1];
        refT = pk.refTMs + u * (pk1.refTMs - pk.refTMs);
        refSpd = pk.refSpeedKmh + u * (pk1.refSpeedKmh - pk.refSpeedKmh);
        refLat = pk.refLatOffsetM + u * (pk1.refLatOffsetM - pk.refLatOffsetM);
        float lat1 = (pPos.x - pk1.x) * pk1.nx + (pPos.z - pk1.z) * pk1.nz;
        trackLat = trackLat + u * (lat1 - trackLat);
    }

    g_hasDelta = true;
    g_curDeltaMs = float(raceTimeMs) - refT;
    g_curDeltaSpeedKmh = g_curSpeedKmh - refSpd;
    g_curLatOffsetM = trackLat - refLat;

    g_curSegmentId = "";
    for (uint i = 0; i < g_brief.segments.Length; i++) {
        VektorSegmentInfo@ seg = g_brief.segments[i];
        if (sEst >= seg.sStartM && sEst <= seg.sEndM) {
            g_curSegmentId = seg.segmentId;
            break;
        }
    }

    for (uint i = 0; i < g_brief.cues.Length; i++) {
        VektorCue@ cue = g_brief.cues[i];
        if (cue.completed) continue;
        if (sEst >= cue.sStartM && sEst <= cue.sEndM) {
            cue.RecordSample(
                raceTimeMs,
                bestK,
                g_curSpeedKmh,
                g_curLatOffsetM,
                vis.InputSteer,
                vis.InputGasPedal,
                vis.InputBrakePedal
            );
        } else if (cue.entered && sEst > cue.sEndM) {
            cue.completed = true;
            TriggerFlashForCue(cue);
        }
    }
}

void OverlayUpdateIdleState(const string &in mapUid, bool inPlayground, bool isFinished) {
    if (!S_OverlayEnabled) {
        g_isDrivingActive = false;
        return;
    }

    if (mapUid != "" && mapUid != g_briefMapUid) {
        g_isDrivingActive = false;
        g_finishCooldownStartMs = -1;
        g_finishRefreshDone = false;
        OverlayResetRunState();
        ScheduleBriefFetch(mapUid, false);
    }

    if (!inPlayground) {
        g_isDrivingActive = false;
        g_hudMode = 0;
    } else if (isFinished) {
        if (g_hudMode == 2) {
            g_finishCooldownStartMs = Time::Now;
            g_finishRefreshDone = false;
            if (g_brief !is null) {
                for (uint i = 0; i < g_brief.cues.Length; i++) {
                    VektorCue@ cue = g_brief.cues[i];
                    if (cue.entered && !cue.completed) {
                        cue.completed = true;
                        TriggerFlashForCue(cue);
                        break;
                    }
                }
            }
        }
        g_isDrivingActive = false;
        g_hudMode = 3;
        if (
            mapUid != ""
            && g_finishCooldownStartMs >= 0
            && !g_finishRefreshDone
            && (Time::Now - g_finishCooldownStartMs) >= 2500
        ) {
            g_finishRefreshDone = true;
            ScheduleBriefFetch(mapUid, true);
        }
    }

    if (!g_isDrivingActive && g_refreshQueued && !g_fetchInFlight && g_queuedMapUid != "") {
        startnew(CoroFetchBrief);
    }

    if (g_flashVerdict != "" && Time::Now > g_flashExpiresWallMs) {
        g_flashVerdict = "";
    }
}

VektorCue@ GetActiveHudCue() {
    if (g_brief is null || g_brief.cues.Length == 0) return null;
    if (g_hudMode == 1) {
        return g_brief.cues[0];
    }
    if (g_hudMode == 2) {
        for (uint i = 0; i < g_brief.cues.Length; i++) {
            VektorCue@ c = g_brief.cues[i];
            if (!c.completed && g_curSM >= c.cueStartM && g_curSM <= c.sEndM) {
                return c;
            }
        }
    }
    return null;
}

void OverlayRenderMenu() {
    if (UI::MenuItem("\\$6cf" + Icons::Tachometer + "\\$z vektor Coaching HUD", "", S_OverlayEnabled)) {
        S_OverlayEnabled = !S_OverlayEnabled;
    }
    if (g_briefMapUid != "" && !g_isDrivingActive) {
        if (UI::MenuItem("   " + Icons::Refresh + " Refresh vektor Brief (" + g_briefSource + ")", "", false)) {
            ScheduleBriefFetch(g_briefMapUid, true);
        }
    }
}

string HudSegmentLabel(const string &in id) {
    if (id.StartsWith("seg_")) {
        array<string> parts = id.Split("_");
        if (parts.Length < 3) return "Track segment";
        string label = "Segment " + Text::ParseInt(parts[1]);
        for (int i = int(parts.Length) - 1; i >= 2; i--) label += " " + parts[i];
        return label;
    }
    if (id.StartsWith("S")) return "Segment " + id.SubStr(1);
    return "Track segment";
}

string HudMapLabel() {
    if (g_brief is null) {
        auto app = cast<CTrackMania>(GetApp());
        if (app !is null && app.RootMap !is null && app.RootMap.MapInfo !is null) {
            return StripFormatCodes(app.RootMap.MapInfo.Name);
        }
        return "Trackmania map";
    }
    if (g_brief.mapName != "" && g_brief.mapName != g_brief.mapUid && g_brief.mapName != "Trackmania map") return StripFormatCodes(g_brief.mapName);
    uint code = 2166136261;
    for (uint i = 0; i < g_brief.mapUid.Length; i++) code = (code ^ uint(g_brief.mapUid[i])) * 16777619;
    return "Unnamed track · " + Text::Format("%08X", code);
}

string HudFeedbackLabel(const string &in headline) {
    array<string> parts = headline.Split(":");
    return parts.Length > 1 ? headline.Replace(parts[0], HudSegmentLabel(parts[0])) : headline;
}

// The native and desktop HUDs share the same five-zone instrument layout.
void OverlayRender() {
    if (!S_OverlayEnabled) return;
    if (S_OverlayAutoHide && g_hudMode == 0) return;
    if (S_OverlayAutoHide && g_hudMode == 3 && g_flashVerdict == "") return;

    float canvasWidth = float(Draw::GetWidth()) / UI::GetScale();
    int width = int(Math::Min(1000.0f, canvasWidth - 48.0f));
    UI::SetNextWindowPos((int(canvasWidth) - width) / 2, 24, UI::Cond::Always);
    UI::SetNextWindowSize(width, 112, UI::Cond::Always);
    UI::PushStyleColor(UI::Col::WindowBg, vec4(0.07f, 0.07f, 0.07f, S_OverlayAlpha));
    UI::PushStyleColor(UI::Col::Border, vec4(0.32f, 0.32f, 0.31f, 1.0f));
    UI::PushStyleColor(UI::Col::Text, vec4(0.97f, 0.98f, 0.99f, 1.0f));
    UI::PushStyleColor(UI::Col::TextDisabled, vec4(0.86f, 0.86f, 0.84f, 1.0f));
    UI::PushStyleVar(UI::StyleVar::WindowPadding, vec2(16, 12));
    UI::PushStyleVar(UI::StyleVar::ItemSpacing, vec2(12, 6));
    int flags = UI::WindowFlags::NoTitleBar | UI::WindowFlags::NoResize
        | UI::WindowFlags::NoCollapse | UI::WindowFlags::NoSavedSettings
        | UI::WindowFlags::NoFocusOnAppearing;
    if (UI::Begin("vektor Coaching HUD", S_OverlayEnabled, flags)) {
        if (g_overlayBackground !is null) {
            vec2 position = UI::GetWindowPos();
            vec2 size = UI::GetWindowSize();
            vec2 imageSize = g_overlayBackground.GetSize();
            float sourceAspect = imageSize.x / imageSize.y;
            float aspect = size.x / size.y;
            vec4 uv = vec4(0, 0, 1, 1);
            if (sourceAspect > aspect) {
                float fraction = aspect / sourceAspect;
                uv = vec4((1.0f - fraction) * 0.5f, 0, (1.0f + fraction) * 0.5f, 1);
            } else {
                float fraction = sourceAspect / aspect;
                uv = vec4(0, (1.0f - fraction) * 0.5f, 1, (1.0f + fraction) * 0.5f);
            }
            UI::DrawList@ background = UI::GetWindowDrawList();
            background.AddImage(g_overlayBackground, position, size, 0xFFFFFFFF, uv);
            background.AddRectFilled(vec4(position.x, position.y, position.x + size.x, position.y + size.y), vec4(0, 0, 0, 0.72f));
        }
        if (UI::BeginTable("vektor-instruments", 5, UI::TableFlags::SizingStretchProp | UI::TableFlags::BordersInnerV)) {
            UI::TableSetupColumn("Track", UI::TableColumnFlags::WidthStretch, 21.0f);
            UI::TableSetupColumn("Pace", UI::TableColumnFlags::WidthStretch, 19.0f);
            UI::TableSetupColumn("Speed", UI::TableColumnFlags::WidthStretch, 12.0f);
            UI::TableSetupColumn("Line", UI::TableColumnFlags::WidthStretch, 17.0f);
            UI::TableSetupColumn("Coaching", UI::TableColumnFlags::WidthStretch, 31.0f);
            UI::TableNextColumn();
            string modeTag = g_hudMode == 1 ? "READY" : (g_hudMode == 3 ? "FINISH" : "LIVE");
            UI::Text("\\$fffvektor  /  " + modeTag + "\\$z");
            UI::Text(HudMapLabel());
            UI::TextDisabled("Local telemetry");
            UI::TableNextColumn();

            UI::TextDisabled(g_hasDelta ? "Pace vs reference" : "Lap time");
            if (g_hasDelta) {
                string color = "\\$fff";
                UI::PushFontSize(30.0f);
                UI::Text(color + Text::Format("%+.3f s\\$z", g_curDeltaMs / 1000.0f));
                UI::PopFontSize();
                UI::TextDisabled(g_curDeltaMs <= 0.0f ? "Ahead of reference" : "Behind reference");
            } else {
                UI::PushFontSize(30.0f);
                UI::Text(g_hudMode == 1 ? "Ready" : Text::Format("%.3f s", Math::Max(0, g_lastRaceTimeMs) / 1000.0f));
                UI::PopFontSize();
                UI::TextDisabled(g_brief is null ? "No reference yet" : "Start when ready");
            }
            UI::TableNextColumn();

            UI::TextDisabled("Speed");
            UI::PushFontSize(24.0f);
            UI::Text(Text::Format("%.0f", g_curSpeedKmh));
            UI::PopFontSize();
            UI::TextDisabled("km/h");
            UI::TableNextColumn();

            UI::TextDisabled("Line position");
            if (g_hasDelta && S_OverlayShowLineBar) {
                float norm = Math::Clamp(0.5f + g_curLatOffsetM / 10.0f, 0.0f, 1.0f);
                float scale = UI::GetScale();
                vec2 origin = UI::GetCursorScreenPos() + vec2(0, 16.0f * scale);
                float railWidth = (float(width) * 0.17f - 32.0f) * scale;
                UI::DrawList@ rail = UI::GetWindowDrawList();
                rail.AddRectFilled(vec4(origin.x, origin.y, origin.x + railWidth, origin.y + 4.0f * scale), vec4(0.15f, 0.19f, 0.29f, 1));
                float middle = origin.x + railWidth * 0.5f;
                rail.AddLine(vec2(middle, origin.y - 4.0f * scale), vec2(middle, origin.y + 8.0f * scale), vec4(0.4f, 0.46f, 0.55f, 1));
                float marker = origin.x + Math::Clamp(norm * railWidth, 2.0f * scale, railWidth - 2.0f * scale);
                vec4 markerColor = Math::Abs(g_curLatOffsetM) > 3.5f ? vec4(0.96f, 0.62f, 0.04f, 1) : vec4(0.96f, 0.96f, 0.95f, 1);
                rail.AddRectFilled(vec4(marker - 2.0f * scale, origin.y - 3.0f * scale, marker + 2.0f * scale, origin.y + 7.0f * scale), markerColor);
                UI::Dummy(vec2(railWidth / scale, 36));
                UI::TextDisabled(Text::Format("Line %+.1f m", g_curLatOffsetM));
            } else {
                UI::Text("—");
                UI::TextDisabled(g_hasDelta ? "Line bar hidden" : "Needs a reference");
            }
            UI::TableNextColumn();

            VektorCue@ activeCue = GetActiveHudCue();
            if (g_flashVerdict != "") {
                string badge = g_flashVerdict == "passed" ? "\\$2e7Passed\\$z"
                    : (g_flashVerdict == "missed" ? "\\$f46Missed\\$z" : "\\$fffFeedback\\$z");
                UI::Text(badge);
                UI::TextWrapped(HudFeedbackLabel(g_flashHeadline));
            } else if (activeCue !is null) {
                UI::Text("\\$fff" + HudSegmentLabel(activeCue.segmentId) + "\\$z");
                UI::TextWrapped(activeCue.shortDrill.Replace(activeCue.segmentId, HudSegmentLabel(activeCue.segmentId)));
            } else {
                UI::Text("\\$fffCoaching\\$z");
                UI::Text(g_hudMode == 1 ? "Ready for your next lap" : (g_brief is null ? "Finish the lap to save" : "Follow your reference line"));
                UI::TextDisabled(g_brief is null ? "Set a reference in lap review" : "Waiting for the next coaching cue");
            }
        UI::EndTable();
        }
    }
    UI::End();
    UI::PopStyleVar(2);
    UI::PopStyleColor(4);
}
