#!/usr/bin/env python3
import os
import requests
from datetime import date
from getpass import getpass
from dotenv import load_dotenv
from garminconnect import Garmin
from datetime import date, timedelta
import pandas as pd
import json
load_dotenv()

# ── Configuración ──────────────────────────────────────────
TELEGRAM_TOKEN   = os.getenv("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")
TOKEN_DIR        = os.path.expanduser("~/.garmin_tokens")
HOY              = date.today().isoformat()
AYER = (date.today() - timedelta(days=1)).isoformat()
HACE_30 = (date.today() - timedelta(days=30)).isoformat()
GROQ_API_KEY = os.getenv("GROQ_API_KEY")


LOCK_FILE = "/tmp/garmin_reporte.lock"

# ¿Ya se envió hoy?
if os.path.exists(LOCK_FILE):
    with open(LOCK_FILE) as f:
        if f.read().strip() == HOY:
            print("⚠️ Reporte de hoy ya enviado.")
            exit()

# 1. Conectar a Garmin
email    = os.getenv("GARMIN_EMAIL")    or input("Email: ")
password = os.getenv("GARMIN_PASSWORD") or getpass("Password: ")
client   = Garmin(email, password)
client.login(tokenstore=TOKEN_DIR)
print("✅ Conectado")


# 2. Jalar datos resumen y ultima actividad
resumen = client.get_user_summary(HOY)

pasos          = resumen['totalSteps']
meta_pasos     = resumen['dailyStepGoal']
calorias       = resumen['activeKilocalories']
calorias_bmr   = resumen['bmrKilocalories']
distancia      = round(resumen['totalDistanceMeters'] / 1000, 2)
minutos_activo = resumen['highlyActiveSeconds'] // 60
fc_reposo      = resumen['restingHeartRate']
fc_reposo_7d   = resumen['lastSevenDaysAvgRestingHeartRate']
estres_prom    = resumen['averageStressLevel']
estres_max     = resumen['maxStressLevel']
bb_manana      = resumen['bodyBatteryAtWakeTime']
bb_actual      = resumen['bodyBatteryMostRecentValue']
sueno_h        = round(resumen['measurableAsleepDuration'] / 3600, 1)
respiracion    = resumen['avgWakingRespirationValue']
pisos          = resumen.get('floorsAscended', 0)
resumen_texto = f"""
📊 Resumen {HOY}
Pasos:        {pasos} / {meta_pasos}
Distancia:    {distancia} km
Calorías:     {calorias} kcal activas + {calorias_bmr} kcal BMR
Activo:       {minutos_activo} min
FC reposo:    {fc_reposo} bpm (prom 7d: {fc_reposo_7d})
Estrés:       {estres_prom} prom / {estres_max} máx
Body Battery: {bb_manana} → {bb_actual}
Sueño:        {sueno_h}h
Respiración:  {respiracion} resp/min
Pisos:        {pisos}
"""

# 2.1 jalar ultimas actividades 30 dias
def segundos_a_pace(vel_metros_por_segundo):
    if not vel_metros_por_segundo:
        return "N/A"
    seg_km = 1000 / vel_metros_por_segundo
    return f"{int(seg_km//60)}:{int(seg_km%60):02d} min/km"

actividades = client.get_activities_by_date(HACE_30, HOY)
for a in actividades:
    activityID = a['activityId']
    tipo       = a['activityType']['typeKey']
    nombre     = a['activityName']
    fecha      = a['startTimeLocal'][:10]
    duracion   = round(a['duration'] / 60, 1)
    calorias   = a['calories']
    fc_prom    = a.get('averageHR', 'N/A')
    actividades_texto = ""
    actividades_texto += f"\n{nombre} ({tipo}) — {fecha}"
    actividades_texto += f"  Duración: {duracion} min | Calorías: {calorias} | FC: {fc_prom}"
    
    # Bici
    if tipo in ['cycling', 'road_biking', 'mountain_biking']:
        actividades_texto += f"  Distancia: {round(a.get('distance',0)/1000,2)} km"
        actividades_texto += f"  Velocidad: {round((a.get('averageSpeed') or 0)*3.6,1)} km/h"
        actividades_texto += f"  Elevación: {a.get('elevationGain','N/A')} m"
        actividades_texto += f"  Z1={round(a.get('hrTimeInZone_1',0)/60,1)}min Z2={round(a.get('hrTimeInZone_2',0)/60,1)}min Z3={round(a.get('hrTimeInZone_3',0)/60,1)}min"
        actividades_texto += f"  Carga: {round(a.get('activityTrainingLoad',0),1)} | Efecto: {a.get('trainingEffectLabel','N/A')}"

    # Correr
    elif tipo == 'running':
        actividades_texto += f"  Distancia: {round(a.get('distance',0)/1000,2)} km"
        actividades_texto += f"  Pace: {segundos_a_pace(a.get('averageSpeed'))}"
        actividades_texto += f"  Z1={round(a.get('hrTimeInZone_1',0)/60,1)}min Z2={round(a.get('hrTimeInZone_2',0)/60,1)}min Z3={round(a.get('hrTimeInZone_3',0)/60,1)}min"
        actividades_texto += f"  Carga: {round(a.get('activityTrainingLoad',0),1)} | Efecto: {a.get('trainingEffectLabel','N/A')}"

    # Gym
    elif tipo == 'strength_training':
        actividades_texto +=f"  FC prom: {fc_prom} bpm"
        try:
            ej = client.get_activity_exercise_sets(activityID)
            from collections import defaultdict
            resumen_ej = defaultdict(lambda: {'series': 0, 'reps': 0, 'peso': 0})
            for s in ej.get('exerciseSets', []):
                if s['setType'] != 'ACTIVE' or not s.get('exercises'):
                    continue
                nombre_ej = s['exercises'][0].get('display', {}).get('value') or s['exercises'][0].get('category', 'UNKNOWN')
                if nombre_ej == 'UNKNOWN':
                    continue
                resumen_ej[nombre_ej]['series'] += 1
                resumen_ej[nombre_ej]['reps']   += s.get('repetitionCount') or 0
                resumen_ej[nombre_ej]['peso']    = (s.get('weight') or 0) / 1000
            for nombre_ej, stats in resumen_ej.items():
                actividades_texto +=f"  · {nombre_ej}: {stats['series']} series x {stats['reps']} reps @ {stats['peso']:.1f} kg"
        except Exception as e:
            print(f"  (no se pudieron cargar ejercicios: {e})")

    # Otras actividades
    else:
        actividades_texto += f"  Distancia: {round(a.get('distance',0)/1000,2)} km"


# ── Alerta de salud ────────────────────────────────────────

hrv_data   = client.get_hrv_data(HOY)
hrv_anoche = hrv_data.get('hrvSummary', {}).get('lastNight', None)
hrv_prom   = hrv_data.get('hrvSummary', {}).get('weeklyAvg', None)
resumen = client.get_user_summary(HOY)
sueno_data   = client.get_sleep_data(AYER)
sueno_res    = sueno_data.get('dailySleepDTO', {})
sueno_profundo = round((sueno_res.get('deepSleepSeconds', 0) or 0) / 60)
alertas = []

# HRV bajo vs promedio semanal
if hrv_anoche and hrv_prom and hrv_anoche != 'N/A' and hrv_prom != 'N/A':
    if float(hrv_anoche) < float(hrv_prom) * 0.85:
        alertas.append(f"⚠️ HRV bajo: {hrv_anoche}ms vs promedio {hrv_prom}ms")

# FC de reposo elevada vs promedio 7 días
if resumen['restingHeartRate'] and resumen['lastSevenDaysAvgRestingHeartRate']:
    if resumen['restingHeartRate'] > resumen['lastSevenDaysAvgRestingHeartRate'] + 5:
        alertas.append(f"⚠️ FC reposo elevada: {resumen['restingHeartRate']} bpm vs promedio {resumen['lastSevenDaysAvgRestingHeartRate']} bpm")

# Body Battery que no recuperó
if resumen['bodyBatteryAtWakeTime'] and resumen['bodyBatteryAtWakeTime'] < 50:
    alertas.append(f"⚠️ Body Battery bajo al despertar: {resumen['bodyBatteryAtWakeTime']}/100")

# Respiración elevada (si tienes baseline)
if resumen['avgWakingRespirationValue'] and resumen['avgWakingRespirationValue'] > 17:
    alertas.append(f"⚠️ Respiración elevada: {resumen['avgWakingRespirationValue']} resp/min")

# Sueño profundo bajo
if sueno_profundo and sueno_profundo < 45:
    alertas.append(f"⚠️ Poco sueño profundo: {sueno_profundo} min")

# Mostrar alertas
if alertas:
    alerta_texto = "🚨 POSIBLE ENFERMEDAD O SOBREENTRENAMIENTO:\n" + "\n".join(alertas)
else:
    alerta_texto = "✅ Sin alertas de salud"



# ── Llamar a Groq ──────────────────────────────────────────
respuesta = requests.post(
    "https://api.groq.com/openai/v1/chat/completions",
    headers={"Authorization": f"Bearer {GROQ_API_KEY}"},
    json={
        "model": "llama-3.3-70b-versatile",
        "messages": [
            {
                "role": "user",
                "content": f"""Eres mi coach deportivo. Responde SOLO con la rutina, sin explicaciones ni introducciones.
REGLAS:
- Revisa mis actividades de los últimos 30 días y NO repitas músculos ni tipo de cardio reciente
- Si hice cardio hace menos de 2 días no lo sugieras salvo que body battery > 70
- Usa los pesos de mis registros como referencia
- Body battery < 35 = entreno ligero, no descanso

MI DIVISIÓN:
- Push: pecho, hombro, tríceps
- Pull: espalda, bíceps  
- Legs: cuádriceps, isquiotibiales, glúteos
- Core: abdomen, lumbar
- Cardio: correr, bici

FORMATO (solo esto, nada más):

📊 HOY
Recuperación: [Buena/Regular/Mala] | Intensidad recomendada: [Alta/Media/Baja]
[una línea justificando con los números]

🏃 RUTINA
[GYM / CORRER / BICI]

SI GYM:
Grupo: [Push/Pull/Legs/Core]
1. Ejercicio — X series x X reps x X kg (descanso: Xs)
2. Ejercicio — X series x X reps x X kg (descanso: Xs)
3. Ejercicio — X series x X reps x X kg (descanso: Xs)
4. Ejercicio — X series x X reps x X kg (descanso: Xs)
5. Ejercicio — X series x X reps x X kg (descanso: Xs)
6. Ejercicio — X series x X reps x X kg (descanso: Xs)

SI CORRER:
cantidad km | X:XX min/km | [base/tempo/intervalos]

SI BICI:
X min | Z[1/2/3] | [recovery/endurance/intervals]

DATOS DE HOY:
{resumen_texto}
ACTIVIDADES 30 DÍAS:
{actividades_texto}
Enviame forzosamente siempre el resultado de ALERTAS DE SALUD:
{alerta_texto}
"""
            }
        ]
    },
    timeout=30
)

analisis = respuesta.json()["choices"][0]["message"]["content"]


# 5. Enviar a Telegram
requests.post(
    f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
    json={"chat_id": TELEGRAM_CHAT_ID, "text": analisis}
)
print("✅ Enviado")
# Marcar como enviado
with open(LOCK_FILE, "w") as f:
    f.write(HOY)