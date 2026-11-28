"""Conservative experimental static-background evidence, independent of body joints."""
import math,time
import cv2,numpy as np

class BackgroundStability:
    def __init__(self):
        self.reference=None;self.reference_boxes=[];self.latest=None;self.last_metrics={}

    def observe(self,bgr,boxes):
        start=time.process_time();gray=cv2.cvtColor(cv2.resize(bgr,(320,180)),cv2.COLOR_BGR2GRAY)
        if self.reference is None:
            self.reference=gray.copy();self.reference_boxes=list(boxes);self.latest=None
            self.last_metrics={'status':'reference_only','cpu_seconds':time.process_time()-start};return None
        mask=np.full(gray.shape,255,np.uint8)
        for box in self.reference_boxes+list(boxes):
            # Include a margin; pose/person foreground cannot establish stability.
            x1=max(0,int(box.x1*320)-16);x2=min(319,int(box.x2*320)+16)
            y1=max(0,int(box.y1*180)-16);y2=min(179,int(box.y2*180)+16)
            cv2.rectangle(mask,(x1,y1),(x2,y2),0,-1)
        points=cv2.goodFeaturesToTrack(self.reference,200,.01,8,mask=mask)
        result=None;metrics={'status':'insufficient_background','cpu_seconds':0}
        if points is not None and len(points)>=20:
            moved,status,error=cv2.calcOpticalFlowPyrLK(self.reference,gray,points,None)
            back,back_status,_=cv2.calcOpticalFlowPyrLK(gray,self.reference,moved,None)
            good=(status[:,0]>0)&(back_status[:,0]>0)&(np.linalg.norm(back[:,0]-points[:,0],axis=1)<1)
            a=points[:,0][good];b=moved[:,0][good]
            if len(a)>=20:
                matrix,inliers=cv2.estimateAffinePartial2D(a,b,method=cv2.RANSAC,ransacReprojThreshold=1)
                if matrix is not None:
                    valid=inliers[:,0]>0;regions=set((int(x//80),int(y//60)) for x,y in a[valid])
                    scale=math.hypot(matrix[0,0],matrix[1,0]);angle=abs(math.degrees(math.atan2(matrix[1,0],matrix[0,0])))
                    translation=math.hypot(matrix[0,2],matrix[1,2]);ratio=float(valid.mean())
                    enough=int(valid.sum())>=20 and len(regions)>=4 and ratio>=.8
                    result=bool(translation<=1.5 and angle<=.5 and abs(scale-1)<=.005) if enough else None
                    metrics={'status':'stable' if result is True else 'moving' if result is False else 'insufficient_background',
                      'inliers':int(valid.sum()),'regions':len(regions),'inlier_ratio':ratio,'translation_pixels_320':translation,'rotation_degrees':angle,'scale':scale}
        self.latest=result;metrics['cpu_seconds']=time.process_time()-start;self.last_metrics=metrics
        return result
