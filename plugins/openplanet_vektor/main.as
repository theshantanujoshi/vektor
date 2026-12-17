// vektor 60Hz local telemetry capture for Trackmania (2020).
// Captures both live player runs and spectated ghosts via VehicleState::ViewingPlayerState()
// and publishes closed JSONL files from a private .part capture.

[Setting category="Capture" name="Enable 60Hz Capture"]
bool S_Enabled = true;

[Setting category="Capture" name="Show Capture Status Window"]
bool S_ShowHud = false;

const float SAMPLE_INTERVAL_MS = 1000.0f / 60.0f;

IO::File@ g_activeFile = null;
string g_activePath = "";
string g_activeMapUid = "";
uint g_lastRaceStartTime = 0;
float g_sampleAccumMs = 0.0f;
uint g_samplesWritten = 0;
bool g_lastGhostFlag = false;
int g_lastWrittenTimeMs = -1;

string JsonEscape(const string &in s) {
    string outStr = s;
    outStr = outStr.Replace("\\", "\\\\");
    outStr = outStr.Replace("\"", "\\\"");
    outStr = outStr.Replace("\r", "\\r");
    outStr = outStr.Replace("\n", "\\n");
    outStr = outStr.Replace("\t", "\\t");
    return outStr;
}

string FormatVec3(const vec3 &in v) {
    return "[" + Text::Format("%.5f", v.x) + ","
               + Text::Format("%.5f", v.y) + ","
               + Text::Format("%.5f", v.z) + "]";
}

string SurfaceName(int mat) {
    // EPlugSurfaceMaterialId mapping matching vektor.adapters.trackmania.ingest
    if (mat < 0) return "Air";
    if (mat == int(CPlugSurface::MaterialId::Dirt) || mat == int(CPlugSurface::MaterialId::DirtRoad)) {
        return "DirtRoad";
    }
    if (mat == int(CPlugSurface::MaterialId::Grass) || mat == int(CPlugSurface::MaterialId::Green)) {
        return "Grass";
    }
    if (mat == int(CPlugSurface::MaterialId::Ice) || mat == int(CPlugSurface::MaterialId::RoadIce)) {
        return "Ice";
    }
    if (mat == int(CPlugSurface::MaterialId::Plastic)) {
        return "Plastic";
    }
    if (mat == int(CPlugSurface::MaterialId::Wood)) {
        return "Wood";
    }
    if (mat == int(CPlugSurface::MaterialId::Turbo) || mat == int(CPlugSurface::MaterialId::Turbo2)) {
        return "Turbo";
    }
    return "Asphalt";
}

bool IsSpectatingGhost(CTrackMania@ app) {
    if (app is null || app.CurrentPlayground is null) return false;
    if (app.CurrentPlayground.GameTerminals.Length == 0) return false;
    auto term = app.CurrentPlayground.GameTerminals[0];
    auto viewing = VehicleState::GetViewingPlayer();
    if (viewing is null) return true;
    return term.ControlledPlayer !is viewing;
}

bool IsRunFinished(CTrackMania@ app) {
    if (app is null || app.CurrentPlayground is null) return true;
    if (app.CurrentPlayground.GameTerminals.Length == 0) return false;
    auto term = app.CurrentPlayground.GameTerminals[0];
    auto seq = term.UISequence_Current;
    return seq == CGamePlaygroundUIConfig::EUISequence::Finish
        || seq == CGamePlaygroundUIConfig::EUISequence::EndRound
        || seq == CGamePlaygroundUIConfig::EUISequence::Podium
        || seq == CGamePlaygroundUIConfig::EUISequence::UIInteraction;
}

int CurrentRaceTimeMs(CTrackMania@ app, CSceneVehicleVisState@ vis) {
    // UINT_MAX is used while spawning, before the game releases the car.
    if (vis is null || vis.RaceStartTime == 0 || vis.RaceStartTime == uint(-1)) return -1;
    if (app !is null && app.Network !is null && app.Network.PlaygroundClientScriptAPI !is null) {
        int gameTime = int(app.Network.PlaygroundClientScriptAPI.GameTime);
        return gameTime - int(vis.RaceStartTime);
    }
    return -1;
}

int OfficialFinishTimeMs(const string &in mapUid) {
#if DEPENDENCY_MLFEEDRACEDATA
    // UI sequences include DNF/end-round/menu transitions. Only the current
    // attempt's checkpoint result proves a finish; its live clock keeps ticking.
    // A local player's result must never be attributed to a spectated ghost.
    if (g_lastGhostFlag || mapUid != g_activeMapUid) return -1;
    auto rd = MLFeed::GetRaceData_V4();
    if (rd is null || rd.Map != mapUid || rd.LocalPlayer is null) return -1;
    auto player = rd.LocalPlayer;
    if (player.StartTime != g_lastRaceStartTime || !player.IsFinished) return -1;
    int finishTime = player.FinishTime;
    if (finishTime >= 0 && finishTime < 2147483647) return finishTime;
#endif
    return -1;
}

void CloseActiveRun(bool completed = false, int finishTimeMs = -1) {
    if (g_activeFile !is null) {
        string result = "{\"type\":\"metadata\",\"completed\":" + (completed ? "true" : "false");
        if (completed && finishTimeMs >= 0) result += ",\"finish_time_ms\":" + tostring(finishTimeMs);
        g_activeFile.WriteLine(result + "}");
        g_activeFile.Flush();
        g_activeFile.Close();
        @g_activeFile = null;
        IO::Move(g_activePath + ".part", g_activePath);
    }
    g_activePath = "";
    g_samplesWritten = 0;
    g_lastWrittenTimeMs = -1;
}

void StartNewRun(CTrackMania@ app, CSceneVehicleVisState@ vis) {
    CloseActiveRun();
    if (app.RootMap is null || app.RootMap.MapInfo is null) return;

    string mapUid = app.RootMap.MapInfo.MapUid;
    string mapName = StripFormatCodes(app.RootMap.MapInfo.Name);
    bool isGhost = IsSpectatingGhost(app);
    string runId = "op_" + mapUid + "_" + tostring(Time::Stamp) + "_" + tostring(Time::Now % 1000);

    string mapFolder = IO::FromStorageFolder("runs/" + mapUid);
    if (!IO::FolderExists(mapFolder)) {
        IO::CreateFolder(mapFolder, true);
    }

    g_activeMapUid = mapUid;
    g_activePath = mapFolder + "/" + runId + ".jsonl";
    g_lastRaceStartTime = vis.RaceStartTime;
    g_sampleAccumMs = 0.0f;
    g_lastGhostFlag = isGhost;
    g_lastWrittenTimeMs = -1;

    @g_activeFile = IO::File(g_activePath + ".part", IO::FileMode::Write);
    string meta = "{\"type\":\"metadata\""
        + ",\"run_id\":\"" + JsonEscape(runId) + "\""
        + ",\"map_uid\":\"" + JsonEscape(mapUid) + "\""
        + ",\"map_name\":\"" + JsonEscape(mapName) + "\""
        + ",\"player_id\":\"" + (isGhost ? "spectated_ghost" : "local_player") + "\""
        + ",\"game_version\":\"2026\""
        + ",\"ruleset\":\"standard_no_tas\""
        + ",\"is_spectated_ghost\":" + (isGhost ? "true" : "false")
        + "}";
    g_activeFile.WriteLine(meta);
}

void WriteSample(CSceneVehicleVisState@ vis, int raceTimeMs) {
    if (g_activeFile is null) return;
    if (raceTimeMs < 0 || raceTimeMs <= g_lastWrittenTimeMs) return;
    g_lastWrittenTimeMs = raceTimeMs;

    float speedMs = vis.WorldVel.Length();
    string flSurf = SurfaceName(int(vis.FLGroundContactMaterial));
    string frSurf = SurfaceName(int(vis.FRGroundContactMaterial));
    string rlSurf = SurfaceName(int(vis.RLGroundContactMaterial));
    string rrSurf = SurfaceName(int(vis.RRGroundContactMaterial));
    bool grounded = (
        int(vis.FLGroundContactMaterial) >= 0
        || int(vis.FRGroundContactMaterial) >= 0
        || int(vis.RLGroundContactMaterial) >= 0
        || int(vis.RRGroundContactMaterial) >= 0
    );

    string line = "{\"t_ms\":" + tostring(raceTimeMs)
        + ",\"pos\":" + FormatVec3(vis.Position)
        + ",\"vel\":" + FormatVec3(vis.WorldVel)
        + ",\"speed_ms\":" + Text::Format("%.5f", speedMs)
        + ",\"heading\":" + FormatVec3(vis.Dir)
        + ",\"up\":" + FormatVec3(vis.Up)
        + ",\"steer\":" + Text::Format("%.5f", vis.InputSteer)
        + ",\"throttle\":" + Text::Format("%.4f", vis.InputGasPedal)
        + ",\"brake\":" + Text::Format("%.4f", vis.InputBrakePedal)
        + ",\"gear\":" + tostring(vis.CurGear)
        + ",\"rpm\":" + Text::Format("%.1f", VehicleState::GetRPM(vis))
        + ",\"fl_slip\":" + Text::Format("%.5f", vis.FLSlipCoef)
        + ",\"fr_slip\":" + Text::Format("%.5f", vis.FRSlipCoef)
        + ",\"rl_slip\":" + Text::Format("%.5f", vis.RLSlipCoef)
        + ",\"rr_slip\":" + Text::Format("%.5f", vis.RRSlipCoef)
        + ",\"fl_surface\":\"" + flSurf + "\""
        + ",\"fr_surface\":\"" + frSurf + "\""
        + ",\"rl_surface\":\"" + rlSurf + "\""
        + ",\"rr_surface\":\"" + rrSurf + "\""
        + ",\"ground_contact\":" + (grounded ? "true" : "false")
        + "}";
    g_activeFile.WriteLine(line);
    g_samplesWritten += 1;
}

void Update(float dt) {
    auto app = cast<CTrackMania>(GetApp());
    string mapUid = (app !is null && app.RootMap !is null && app.RootMap.MapInfo !is null)
        ? app.RootMap.MapInfo.MapUid
        : "";
    bool inPlayground = (app !is null && app.CurrentPlayground !is null && app.RootMap !is null);
    int officialFinishMs = inPlayground ? OfficialFinishTimeMs(mapUid) : -1;
    bool isFinished = inPlayground ? (IsRunFinished(app) || officialFinishMs >= 0) : false;

    OverlayUpdateIdleState(mapUid, inPlayground, isFinished);

    if (!S_Enabled) {
        CloseActiveRun();
        if (inPlayground && !isFinished) {
            auto overlayVis = VehicleState::ViewingPlayerState();
            if (overlayVis !is null) {
                int overlayTimeMs = CurrentRaceTimeMs(app, overlayVis);
                g_sampleAccumMs += dt;
                if (overlayTimeMs < 0 || g_sampleAccumMs >= SAMPLE_INTERVAL_MS) {
                    if (g_sampleAccumMs >= SAMPLE_INTERVAL_MS) {
                        g_sampleAccumMs = Math::Mod(g_sampleAccumMs, SAMPLE_INTERVAL_MS);
                    }
                    OverlayStep60Hz(overlayVis, overlayTimeMs);
                }
            }
        }
        return;
    }

    if (!inPlayground) {
        CloseActiveRun();
        return;
    }
    if (isFinished) {
        if (officialFinishMs >= 0) CloseActiveRun(true, officialFinishMs);
        // The MLFeed checkpoint event can follow the finish UI transition.
        // Retain the handle until it arrives, or close unfinished on a later
        // restart/map change/destruction. No-dependency captures close now.
#if !DEPENDENCY_MLFEEDRACEDATA
        CloseActiveRun();
#endif
        return;
    }

    auto vis = VehicleState::ViewingPlayerState();
    if (vis is null) {
        CloseActiveRun();
        return;
    }

    int raceTimeMs = CurrentRaceTimeMs(app, vis);
    if (raceTimeMs < 0) {
        // Still in pre-start 3-2-1 countdown; wait until race clock reaches GO.
        CloseActiveRun();
        OverlayStep60Hz(vis, raceTimeMs);
        return;
    }

    bool isGhost = IsSpectatingGhost(app);
    bool newRun = (
        g_activeFile is null
        || mapUid != g_activeMapUid
        || vis.RaceStartTime != g_lastRaceStartTime
        || isGhost != g_lastGhostFlag
    );
    if (newRun) {
        StartNewRun(app, vis);
        WriteSample(vis, raceTimeMs);
        OverlayStep60Hz(vis, raceTimeMs);
        return;
    }

    g_sampleAccumMs += dt;
    if (g_sampleAccumMs >= SAMPLE_INTERVAL_MS) {
        g_sampleAccumMs = Math::Mod(g_sampleAccumMs, SAMPLE_INTERVAL_MS);
        WriteSample(vis, raceTimeMs);
        OverlayStep60Hz(vis, raceTimeMs);
    }
}

void RenderMenu() {
    if (UI::MenuItem("\\$6cf" + Icons::LineChart + "\\$z vektor Telemetry Capture", "", S_Enabled)) {
        S_Enabled = !S_Enabled;
    }
    OverlayRenderMenu();
}

void Render() {
    OverlayRender();
    if (!S_ShowHud || g_activeFile is null) return;
    if (UI::Begin("vektor Capture", S_ShowHud, UI::WindowFlags::AlwaysAutoResize)) {
        UI::Text("Map: " + g_activeMapUid);
        UI::Text("Mode: " + (g_lastGhostFlag ? "Spectated Ghost" : "Live Player"));
        UI::Text("Samples: " + tostring(g_samplesWritten));
    }
    UI::End();
}

void OnDestroyed() {
    CloseActiveRun();
}
