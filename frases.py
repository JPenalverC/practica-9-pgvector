"""Las frases de la práctica: 5 por tenant.

Dos clientes que comparten la misma base de datos y la misma tabla:
  · acme    -> el servicio de soporte informático de ACME (como en las prácticas anteriores)
  · clinica -> una clínica dental
Los dos tienen una frase sobre su horario a propósito: la misma pregunta debe devolver la de cada uno.
"""

FRASES = {
    "acme": [
        "Para restablecer la contraseña entra en el portal y pulsa «He olvidado mi contraseña».",
        "La VPN se conecta con el cliente corporativo y tu usuario de dominio.",
        "Las impresoras de la segunda planta se configuran desde el panel de impresión.",
        "El servicio técnico atiende de lunes a viernes de 8 a 18 horas.",
        "Los portátiles nuevos se solicitan con un ticket al departamento de compras.",
    ],
    "clinica": [
        "Las citas se pueden cancelar hasta 24 horas antes sin coste.",
        "La primera revisión y la limpieza son gratuitas.",
        "Trabajamos con las principales mutuas de salud.",
        "La clínica abre de lunes a sábado de 10 a 20 horas.",
        "Para urgencias dentales fuera de horario llama al teléfono de guardia.",
    ],
}

# Consultas de ejemplo
CONSULTAS = [
    ("acme", "No me acuerdo de mi clave"),
    ("acme", "¿Cuándo estáis abiertos?"),
    ("clinica", "¿Cuándo estáis abiertos?"),
    ("clinica", "¿Qué horario tenéis?"),
    ("clinica", "Me duele muchísimo una muela y es domingo"),
]
