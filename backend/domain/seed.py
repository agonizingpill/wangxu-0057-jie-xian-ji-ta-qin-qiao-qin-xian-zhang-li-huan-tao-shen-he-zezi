"""Synthetic bridge measurements and sealed shop sets."""


def seed(conn):
    with conn.cursor() as cursor:
        cursor.executemany("INSERT INTO instruments VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING",[
            ("GT-101",638,"fixed",2.2),("GT-102",700,"fixed",2.2),("GT-103",638,"floating",2.2),
        ])
        cursor.executemany("INSERT INTO sets(code,package_ref,gauge_index,alloy_index,bridge_type) "
                           "VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",[
            ("KIT-16","PKG-016",11,.55,"fixed"),("KIT-17","PKG-017",12,.55,"fixed"),
            ("KIT-18","PKG-018",11,.55,"floating"),
        ])
        points=[]
        for i in range(48):
            scale=608+(i*9)%55
            gauge=8+((i*7)%23)*.25
            alloy=((i*11)%21)/20
            action=1.6+((i*17)%27)*.05
            tension=173+8*gauge+55*alloy+.25*(scale-600)
            outcome=action+.039*gauge+.22*alloy+.002*(scale-600)
            points.append((f"BENCH-{i:02}","fixed",scale,gauge,alloy,action,tension,outcome))
        cursor.executemany("INSERT INTO bench_histories VALUES(%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",points)
