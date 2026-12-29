package org.puneet.cloudsimplus.hiippo.runtime;

import com.google.gson.JsonSyntaxException;
import com.google.gson.stream.JsonReader;
import com.google.gson.stream.JsonToken;
import java.io.IOException;
import java.io.StringReader;
import java.math.BigDecimal;
import java.nio.ByteBuffer;
import java.nio.charset.*;
import java.security.MessageDigest;
import java.util.*;

/** Strict JSON reading shared by the versioned configuration documents. */
public final class StrictJson {
    private StrictJson() {}

    /** Non-lenient JSON reader: duplicate keys, non-finite numbers and trailing content are all rejections. */
    public static Map<String,Object> parse(byte[] bytes) {
        String text;
        try {
            text=StandardCharsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPORT)
                .onUnmappableCharacter(CodingErrorAction.REPORT).decode(ByteBuffer.wrap(bytes)).toString();
        } catch(CharacterCodingException error) { throw new IllegalArgumentException("config must contain valid UTF-8"); }
        // Gson would skip it, but the Python reader of the same documents refuses it too.
        if(text.startsWith("\uFEFF")) throw new IllegalArgumentException("invalid JSON: remove the byte order mark at the start");
        try(var reader=new JsonReader(new StringReader(text))) {
            reader.setLenient(false);
            Object value=read(reader,"");
            if(reader.peek()!=JsonToken.END_DOCUMENT) throw new JsonSyntaxException("trailing content after the root object");
            if(!(value instanceof Map<?,?> root)) throw new JsonSyntaxException("the root value must be an object");
            return cast(root);
        } catch(IllegalArgumentException error) { throw error; }
        catch(Exception error) { throw new IllegalArgumentException("invalid JSON: "+detail(error)); }
    }
    private static String detail(Exception error) {
        String message=error.getMessage()==null?error.getClass().getSimpleName():error.getMessage();
        int line=message.indexOf(" at line ");
        String detail=line>=0?"malformed"+message.substring(line):message;
        int newline=detail.indexOf('\n');
        return newline<0?detail:detail.substring(0,newline);
    }
    private static Object read(JsonReader reader,String path) throws IOException {
        return switch(reader.peek()) {
            case BEGIN_OBJECT -> {
                reader.beginObject();
                var object=new LinkedHashMap<String,Object>();
                while(reader.hasNext()) {
                    String key=reader.nextName(), child=path.isEmpty()?key:path+"."+key;
                    if(object.containsKey(key)) throw new IllegalArgumentException("duplicate field: "+child);
                    object.put(key,read(reader,child));
                }
                reader.endObject(); yield object;
            }
            case BEGIN_ARRAY -> {
                reader.beginArray();
                var array=new ArrayList<Object>();
                while(reader.hasNext()) array.add(read(reader,path+"["+array.size()+"]"));
                reader.endArray(); yield array;
            }
            case STRING -> reader.nextString();
            case NUMBER -> {
                String literal=reader.nextString();
                if(literal.equals("NaN")||literal.equals("Infinity")||literal.equals("-Infinity"))
                    throw new IllegalArgumentException("invalid JSON: non-finite number");
                if(!literal.matches("-?(0|[1-9][0-9]*)(\\.[0-9]+)?([eE][+-]?[0-9]+)?"))
                    throw new IllegalArgumentException("invalid JSON: malformed number "+literal);
                yield decimal(literal);
            }
            case BOOLEAN -> reader.nextBoolean();
            case NULL -> { reader.nextNull(); yield null; }
            default -> throw new JsonSyntaxException("unexpected token "+reader.peek()+" at '"+(path.isEmpty()?"root":path)+"'");
        };
    }
    /** BigDecimal has its own limits for exponents, so those of more than nine digits are decided here. */
    private static BigDecimal decimal(String literal) {
        String[] parts=literal.split("[eE]");
        if(parts.length==1 || parts[1].replaceFirst("^[+-]?0*","").length()<=9) return new BigDecimal(literal);
        if(parts[0].matches("[-0.]*")) return BigDecimal.ZERO;
        throw new IllegalArgumentException("invalid JSON: number out of range");
    }
    @SuppressWarnings("unchecked") static Map<String,Object> cast(Map<?,?> value) { return (Map<String,Object>)value; }
    public static Map<String,Object> unknown(Map<?,?> document,List<String> allowed,String path) {
        var object=cast(document);
        for(String key:object.keySet()) if(!allowed.contains(key))
            throw new IllegalArgumentException("unknown field: "+(path.isEmpty()?key:path+"."+key));
        return object;
    }
    public static String string(Object value) { return value instanceof String text?text:null; }
    public static BigDecimal number(Object value) { return value instanceof BigDecimal decimal?decimal:null; }
    static boolean integral(BigDecimal value) { return value.stripTrailingZeros().scale()<=0; }
    static boolean fits(BigDecimal value,long minimum,long maximum) {
        return integral(value) && value.compareTo(BigDecimal.valueOf(minimum))>=0 && value.compareTo(BigDecimal.valueOf(maximum))<=0;
    }
    public static boolean integer(Object value,long minimum,long maximum) {
        BigDecimal declared=number(value);
        return declared!=null && fits(declared,minimum,maximum);
    }
    public static String sha256(byte[] bytes) {
        try { return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(bytes)); }
        catch(java.security.NoSuchAlgorithmException error) { throw new IllegalStateException(error); }
    }
}
