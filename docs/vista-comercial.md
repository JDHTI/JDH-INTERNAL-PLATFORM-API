# Vista comercial

Desde el 2026-12-18, BI y los administradores de la plataforma (owner, admin) pueden ver Comercial
como lo ve un vendedor, un coordinador o un director del maestro comercial, y trabajar como esa
persona.

## Quién y como quién

- **Quién la usa:** un owner o admin de la plataforma, o un miembro del área BI. Se revisa en
  cada petición: quien deja de serlo sale de la vista en su siguiente petición.
- **Como quién:** una persona del maestro comercial del DWH:
  - vendedor activo (`consumo.vendedores`);
  - coordinador (`consumo.supervisores`, rol Coordinador o Coordinador y Director, con equipo);
  - director (`consumo.supervisores`, rol Director o Coordinador y Director).

  Nunca otro usuario de la plataforma como tal.

## Qué cambia dentro de la vista

| Qué | Dentro de la vista |
| --- | --- |
| Permisos y menú | Los de la persona: las áreas y roles de su usuario de la plataforma si tiene uno (se busca por su correo del maestro); si no, el rol de Comercial de su tipo: «Asesor comercial», «Coordinador» o «Director». El rol global (owner, admin) no cuenta |
| Clientes | Vendedor: sus códigos (todos los de su correo). Coordinador: los vendedores activos de sus equipos. Director: todos |
| «Mis» registros | Los de su usuario; sin usuario, ninguno propio. En el cotizador, un vendedor ve además las cotizaciones de sus clientes y las que el usuario real hizo como él; en Excepciones de margen, también las solicitudes que el usuario real pidió desde la vista |
| Aprobador asignado | Un director o coordinador ve y decide las excepciones de margen asignadas a su correo |
| Autor | Siempre el usuario real: `created_by`, `updated_by`, `sent_by` y los demás, y el registro de eventos |
| Campana | La del usuario real |

Lo que se hace en la vista es real («Real, sin marca», decisión del 2026-12-18): el vendedor ve en
su cotizador lo que el usuario real cotizó para sus clientes, y al aprobador le llegan las
notificaciones.

## Cómo funciona

- `GET /api/v1/commercial-view`: `can_use` y la vista activa (`active`, o `null`).
- `GET /api/v1/commercial-view/people?kind=seller|coordinator|director&q=`: hasta 50 personas
  activas, con `has_user`.
- `POST /api/v1/commercial-view` `{kind, code}`: entra a la vista por ocho horas y pone la cookie
  `internal_platform_view`.
- `DELETE /api/v1/commercial-view`: sale y borra la cookie. Cerrar sesión también la borra.

La vista se guarda en Redis (`commercial-view:<user_id>`, ocho horas). La cookie solo indica que
hay que buscarla, y sin la vista guardada no da nada. Estos cuatro endpoints siempre trabajan
como el usuario real. Entrar y salir quedan en el registro de permisos con los eventos
`commercial_view_started` y `commercial_view_ended`.

Por dentro, el `Principal` conserva al usuario real (`user_id`, `email`) y lleva la persona en
`view`. Los permisos y el alcance comercial se leen de `access_user_id` e `identity_email`.
