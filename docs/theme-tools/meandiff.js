const {PNG}=require('pngjs'),fs=require('fs');const [x,y]=process.argv.slice(2);const a=PNG.sync.read(fs.readFileSync(x)),b=PNG.sync.read(fs.readFileSync(y));let s=0;
for(let i=0;i<a.data.length;i+=4)s+=Math.abs(a.data[i]-b.data[i])+Math.abs(a.data[i+1]-b.data[i+1])+Math.abs(a.data[i+2]-b.data[i+2]);console.log(x.split('/').pop(),'change over 1 s:',(s/(a.data.length/4)).toFixed(2));
