"""RO boss forecast. All datetimes are JST-aware; probabilities are model estimates."""
import datetime as datetime_module

JST = datetime_module.timezone(datetime_module.timedelta(hours=9))
DELTA = datetime_module.timedelta

def parse_dt(value):
    if isinstance(value, datetime_module.datetime):
        d=value
    else:
        d=datetime_module.datetime.fromisoformat(str(value))
    return d.replace(tzinfo=JST) if d.tzinfo is None else d.astimezone(JST)

def cdf(elapsed, minimum, maximum):
    if minimum == maximum:
        return float(elapsed >= minimum)
    return max(0.0, min(1.0, (elapsed-minimum)/(maximum-minimum)))

def conditional(elapsed, minimum, maximum, absent_elapsed=None):
    current=cdf(elapsed,minimum,maximum)
    if absent_elapsed is None or absent_elapsed < minimum:
        return current
    base=cdf(absent_elapsed,minimum,maximum)
    if base >= 1.0:
        return None
    return max(0.0,min(1.0,(current-base)/(1.0-base)))

def maintenance_windows(start, end, exceptions=()):
    """Regular Tuesday 10-15; overrides replace that week's Tuesday.

    `kind=holiday` on a Tuesday moves the window to Wednesday.
    `kind=override` or `rescheduled` specifies exact start/end and replaces
    the regular maintenance in that ISO week. `kind=extra` adds a window.
    """
    start=parse_dt(start);end=parse_dt(end)
    byweek={};extras=[];holidays=set()
    for row in exceptions:
        kind=str(row.get('kind') or 'override').lower()
        try:
            a=parse_dt(row['start_at']);b=parse_dt(row['end_at'])
        except (ValueError,KeyError,TypeError):continue
        if kind=='holiday':
            holidays.add(a.date());continue
        if b<=a:continue
        if kind in ('extra','emergency','臨時'):
            extras.append((a,b))
        else:
            # A Wednesday override replaces the Tuesday in the same ISO week.
            monday=a.date()-DELTA(days=a.weekday())
            byweek[monday]=(a,b)
    monday=(start.date()-DELTA(days=start.weekday()))-DELTA(days=7)
    last=end.date()+DELTA(days=7)
    result=list(extras)
    while monday<=last:
        if monday in byweek:
            result.append(byweek[monday])
        else:
            tuesday=monday+DELTA(days=1)
            actual=tuesday+DELTA(days=1) if tuesday in holidays else tuesday
            a=datetime_module.datetime.combine(actual,datetime_module.time(10),JST)
            result.append((a,a+DELTA(hours=5)))
        monday+=DELTA(days=7)
    return sorted([(a,b) for a,b in result if a<=end and b>=start])

def in_maintenance(t, exceptions=()):
    t=parse_dt(t)
    return any(a<=t<b for a,b in maintenance_windows(t-DELTA(days=2),t+DELTA(days=2),exceptions))

def predict(place, events, t=None, maintenance=()):
    t=parse_dt(t or datetime_module.datetime.now(JST))
    a=int(place['min_min']);b=int(place['max_min'])
    if a<0 or b<a:raise ValueError('Invalid respawn range')
    anchor=None;absent=None;seen=None;inferred=False;status='不明';uncertain=False
    seq=sorted((e for e in events if int(e['place_id'])==int(place['id']) and parse_dt(e['at'])<=t),key=lambda e:(parse_dt(e['at']),e.get('id',0)))
    for e in seq:
        x=parse_dt(e['at']);kind=e['kind']
        if kind=='kill':
            anchor=x;absent=None;seen=None;inferred=False;uncertain=False;status='討伐'
        elif kind=='seen':
            seen=x;absent=None;status='出現確認済み（現在の存在は未保証）'
        elif kind=='absent':
            # If we saw the boss, it must have been killed after that sighting.
            if seen is not None and x>seen:
                anchor=seen+(x-seen)/2
                seen=None;absent=None;inferred=True;uncertain=False;status='他者討伐推定'
            elif anchor is not None:
                elapsed=(x-anchor).total_seconds()/60
                if elapsed>=b:
                    if inferred:
                        # Do not silently manufacture a chain of fictitious kills.
                        uncertain=True;status='推定後も不在（再討伐時刻不明）'
                    else:
                        # User-chosen heuristic: midpoint of the previous spawn window.
                        anchor=anchor+DELTA(minutes=(a+b)/2)
                        absent=None;inferred=True;status='他者討伐推定'
                elif elapsed>=a:
                    absent=x;status='不在確認'
                else:
                    status='最短再出現前に不在'
            else:status='不在確認（基準時刻不明）'
    if anchor is None:
        return dict(prob=None,earliest=None,latest=None,status=status,inferred=False,maintenance=in_maintenance(t,maintenance),confidence='unknown')
    earliest=anchor+DELTA(minutes=a);latest=anchor+DELTA(minutes=b)
    if uncertain:
        probability=None
    elif seen is not None and seen>=anchor:
        # Spawn was observed; 100% is confirmation of past spawn, not current presence.
        probability=1.0
    else:
        elapsed=(t-anchor).total_seconds()/60
        absent_elapsed=(absent-anchor).total_seconds()/60 if absent else None
        probability=conditional(elapsed,a,b,absent_elapsed)
    return dict(prob=round(probability*100,1) if probability is not None else None,
                earliest=earliest.isoformat(timespec='seconds'),latest=latest.isoformat(timespec='seconds'),
                status=status,inferred=inferred,maintenance=in_maintenance(t,maintenance),
                confidence='unknown' if uncertain else ('estimated' if inferred else 'observed'))
